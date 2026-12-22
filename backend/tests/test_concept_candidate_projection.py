"""Pure Concept / Relation candidate projection with source provenance."""

from __future__ import annotations

import pytest

from app.services import concept_candidate_projection as projection

WORKSPACE = {
    "id": "thread-1",
    "revision": 3,
    "title": "线性代数",
    "problemStatement": "复习特征值",
}

UNIT = {
    "documentId": "doc-1",
    "learningUnitId": "unit-1",
    "revision": "rev-1",
    "title": "线性代数",
    "keyPoints": ["特征值", "特征向量"],
    "difficulties": ["相似对角化"],
    "chunkIds": ["chunk-2", "chunk-1"],
}

NOTE = {
    "noteId": "note-1",
    "revision": 2,
    "title": "线性代数",
    "bodyMarkdown": "# 特征值\n说明\n## 特征向量\n",
    "deleted": False,
}

CHECKPOINT = {
    "checkpointId": "cp-1",
    "sequence": 1,
    "entryKind": "learning_record",
    "learnerQuote": "特征值",
    "checkpointSummary": "复盘特征值",
}


def _by_label(items: list[dict], label: str) -> dict:
    matches = [item for item in items if item["label"] == label]
    assert len(matches) == 1, [item["label"] for item in items]
    return matches[0]


def _assert_provenance(source: dict) -> None:
    assert set(source) == {"sourceType", "revision", "locator"}
    assert isinstance(source["sourceType"], str) and source["sourceType"]
    assert "revision" in source
    assert isinstance(source["locator"], dict) and source["locator"]


def test_concept_candidate_joins_multiple_sources_with_provenance() -> None:
    result = projection.build_concept_candidate_projection(
        workspace=WORKSPACE,
        learning_units=[UNIT],
        notes=[NOTE],
        checkpoints=[CHECKPOINT],
    )

    assert result["projectionVersion"] == "concept_candidate_projection_v1"
    assert result["workspace"] == {"id": "thread-1", "revision": 3}
    assert result["readOnly"] is True
    assert result["writesFormalFacts"] is False
    assert result["stamp"].startswith("sha256:")
    assert result["limitations"]

    for concept in result["concepts"]:
        assert concept["status"] == "unconfirmed"
        assert concept["confirmed"] is False
        assert concept["uncertainty"] == {
            "state": "unconfirmed",
            "basis": "candidate_only",
        }
        assert concept["origin"] == "derived"
        for source in concept["sources"]:
            _assert_provenance(source)

    shared = _by_label(result["concepts"], "线性代数")
    assert {source["sourceType"] for source in shared["sources"]} == {
        "study_thread",
        "learning_unit",
        "note",
    }
    unit_source = next(
        source
        for source in shared["sources"]
        if source["sourceType"] == "learning_unit"
    )
    assert unit_source == {
        "sourceType": "learning_unit",
        "revision": "rev-1",
        "locator": {
            "documentId": "doc-1",
            "learningUnitId": "unit-1",
            "chunkIds": ["chunk-1", "chunk-2"],
        },
    }
    note_source = next(
        source for source in shared["sources"] if source["sourceType"] == "note"
    )
    assert note_source == {
        "sourceType": "note",
        "revision": 2,
        "locator": {"noteId": "note-1", "field": "title"},
    }
    thread_source = next(
        source
        for source in shared["sources"]
        if source["sourceType"] == "study_thread"
    )
    assert thread_source == {
        "sourceType": "study_thread",
        "revision": 3,
        "locator": {"threadId": "thread-1", "field": "title"},
    }

    eigenvalue = _by_label(result["concepts"], "特征值")
    assert {
        source["sourceType"] for source in eigenvalue["sources"]
    } == {"learning_unit", "note", "checkpoint"}
    checkpoint_source = next(
        source
        for source in eigenvalue["sources"]
        if source["sourceType"] == "checkpoint"
    )
    assert checkpoint_source == {
        "sourceType": "checkpoint",
        "revision": 1,
        "locator": {
            "threadId": "thread-1",
            "checkpointId": "cp-1",
            "field": "learnerQuote",
        },
    }
    note_heading = next(
        source
        for source in eigenvalue["sources"]
        if source["sourceType"] == "note"
    )
    assert note_heading["locator"] == {
        "noteId": "note-1",
        "field": "heading",
        "index": 0,
    }
    assert _by_label(result["concepts"], "特征向量")["sources"]


def test_relation_candidate_carries_type_expression_and_unconfirmed_state() -> None:
    result = projection.build_concept_candidate_projection(
        workspace=WORKSPACE,
        learning_units=[UNIT],
        notes=[NOTE],
        checkpoints=[],
    )
    concepts = result["concepts"]
    left = _by_label(concepts, "线性代数")
    right = _by_label(concepts, "特征值")
    relations = [
        relation
        for relation in result["relations"]
        if {relation["fromConceptId"], relation["toConceptId"]}
        == {left["id"], right["id"]}
    ]
    assert len(relations) == 1
    relation = relations[0]
    assert relation["relationType"] == "co_occurs_in_source"
    assert "线性代数" in relation["expression"]
    assert "特征值" in relation["expression"]
    assert relation["status"] == "unconfirmed"
    assert relation["confirmed"] is False
    assert relation["uncertainty"] == {
        "state": "unconfirmed",
        "basis": "candidate_only",
    }
    assert relation["origin"] == "derived"
    source_types = {source["sourceType"] for source in relation["sources"]}
    assert source_types == {"learning_unit", "note"}
    for source in relation["sources"]:
        _assert_provenance(source)
        if source["sourceType"] == "learning_unit":
            assert source["revision"] == "rev-1"
        if source["sourceType"] == "note":
            assert source["revision"] == 2


def test_model_proposed_candidates_stay_unconfirmed_and_can_have_no_sources() -> None:
    result = projection.build_concept_candidate_projection(
        workspace={
            "id": "thread-2",
            "revision": 1,
            "title": None,
            "problemStatement": "准备期中",
        },
        proposed_concepts=[
            {
                "label": "模型概念",
                "description": "模型提出的候选",
                "proposedBy": "model",
            },
            {
                "label": "带来源概念",
                "proposedBy": "model",
                "sources": [
                    {
                        "sourceType": "model_inference",
                        "revision": "prompt-v1",
                        "locator": {"model": "test-model"},
                    }
                ],
            },
        ],
        proposed_relations=[
            {
                "fromLabel": "模型概念",
                "toLabel": "带来源概念",
                "relationType": "prerequisite_for",
                "expression": "先理解模型概念，再看带来源概念",
                "proposedBy": "model",
            }
        ],
    )

    derived = _by_label(result["concepts"], "准备期中")
    assert derived["origin"] == "derived"
    assert derived["sources"][0]["sourceType"] == "study_thread"
    assert derived["sources"][0]["locator"] == {
        "threadId": "thread-2",
        "field": "problemStatement",
    }

    proposed = _by_label(result["concepts"], "模型概念")
    assert proposed["origin"] == "proposed"
    assert proposed["status"] == "unconfirmed"
    assert proposed["confirmed"] is False
    assert proposed["sources"] == []
    assert proposed["proposedBy"] == ["model"]
    assert proposed["description"] == "模型提出的候选"

    sourced = _by_label(result["concepts"], "带来源概念")
    assert sourced["sources"] == [
        {
            "sourceType": "model_inference",
            "revision": "prompt-v1",
            "locator": {"model": "test-model"},
        }
    ]

    assert len(result["relations"]) == 1
    relation = result["relations"][0]
    assert relation["relationType"] == "prerequisite_for"
    assert relation["expression"] == "先理解模型概念，再看带来源概念"
    assert relation["status"] == "unconfirmed"
    assert relation["confirmed"] is False
    assert relation["uncertainty"]["state"] == "unconfirmed"
    assert relation["origin"] == "proposed"
    assert relation["sources"] == []
    assert relation["proposedBy"] == ["model"]
    assert result["readOnly"] is True
    assert result["writesFormalFacts"] is False


def test_stamp_is_deterministic_and_bound_to_workspace_identity_and_revision() -> None:
    proposals = {
        "proposed_concepts": [
            {
                "label": "模型-概念",
                "description": "正序提出",
                "proposedBy": "model",
            },
            {
                "label": "模型概念",
                "description": "并列提出的另一种写法",
                "proposedBy": "other",
            },
        ],
        "proposed_relations": [],
    }
    forward = projection.build_concept_candidate_projection(
        workspace=WORKSPACE,
        learning_units=[UNIT],
        notes=[NOTE],
        checkpoints=[CHECKPOINT],
        proposed_concepts=proposals["proposed_concepts"],
        proposed_relations=proposals["proposed_relations"],
    )
    backward = projection.build_concept_candidate_projection(
        workspace=WORKSPACE,
        learning_units=[UNIT],
        notes=[NOTE],
        checkpoints=[CHECKPOINT],
        proposed_concepts=list(reversed(proposals["proposed_concepts"])),
        proposed_relations=list(reversed(proposals["proposed_relations"])),
    )
    assert forward == backward
    assert forward["stamp"] == backward["stamp"]
    merged = _by_label(forward["concepts"], "模型概念")
    assert len(
        [
            item
            for item in forward["concepts"]
            if item["id"] == merged["id"]
        ]
    ) == 1
    assert merged["description"] in {"正序提出", "并列提出的另一种写法"}
    assert sorted(merged["proposedBy"]) == ["model", "other"]

    next_revision = projection.build_concept_candidate_projection(
        workspace={**WORKSPACE, "revision": 4},
        learning_units=[UNIT],
        notes=[NOTE],
        checkpoints=[CHECKPOINT],
        proposed_concepts=proposals["proposed_concepts"],
    )
    assert next_revision["workspace"] == {"id": "thread-1", "revision": 4}
    assert next_revision["stamp"] != forward["stamp"]

    next_note = projection.build_concept_candidate_projection(
        workspace=WORKSPACE,
        learning_units=[UNIT],
        notes=[{**NOTE, "revision": 3}],
        checkpoints=[CHECKPOINT],
        proposed_concepts=proposals["proposed_concepts"],
    )
    assert next_note["stamp"] != forward["stamp"]

    other_workspace = projection.build_concept_candidate_projection(
        workspace={**WORKSPACE, "id": "thread-other"},
        learning_units=[UNIT],
        notes=[NOTE],
        checkpoints=[CHECKPOINT],
        proposed_concepts=proposals["proposed_concepts"],
    )
    assert other_workspace["stamp"] != forward["stamp"]
    assert other_workspace["concepts"][0]["id"] != forward["concepts"][0]["id"]


def test_invalid_proposals_and_sources_fail_closed() -> None:
    with pytest.raises(projection.ConceptCandidateError) as missing_endpoint:
        projection.build_concept_candidate_projection(
            workspace=WORKSPACE,
            proposed_concepts=[{"label": "甲"}],
            proposed_relations=[
                {"fromLabel": "甲", "toLabel": "不存在", "relationType": "related_to"}
            ],
        )
    assert missing_endpoint.value.code == "INVALID_CONCEPT_CANDIDATE_INPUT"
    assert missing_endpoint.value.status == 422

    with pytest.raises(projection.ConceptCandidateError):
        projection.normalize_source(
            {"sourceType": "note", "locator": {"noteId": "note-1"}}
        )

    with pytest.raises(projection.ConceptCandidateError):
        projection.build_concept_candidate_projection(
            workspace=WORKSPACE,
            proposed_concepts=[{"label": "甲"}, {"label": "乙"}],
            proposed_relations=[
                {"fromLabel": "甲", "toLabel": "甲", "relationType": "related_to"}
            ],
        )

    with pytest.raises(projection.ConceptCandidateError):
        projection.build_concept_candidate_projection(
            workspace=WORKSPACE,
            proposed_concepts=[{"label": "！！！"}],
        )
