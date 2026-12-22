"""Deterministic fixture for the read-only Concept Map overlay projection."""

from __future__ import annotations

import json

from app.services import concept_overlay_projection as overlays

WORKSPACE = {"id": "thread-1", "revision": 4}

CONCEPTS = [
    {
        "id": "concept-eigenvalue",
        "label": "特征值",
        "description": None,
        "status": "unconfirmed",
        "confirmed": False,
        "uncertainty": {"state": "unconfirmed", "basis": "candidate_only"},
        "origin": "derived",
        "proposedBy": [],
        "sources": [
            {
                "sourceType": "learning_unit",
                "revision": "rev-1",
                "locator": {
                    "documentId": "doc-1",
                    "learningUnitId": "unit-1",
                    "chunkIds": ["chunk-1"],
                },
            }
        ],
    },
    {
        "id": "concept-eigenvector",
        "label": "特征向量",
        "description": None,
        "status": "unconfirmed",
        "confirmed": False,
        "uncertainty": {"state": "unconfirmed", "basis": "candidate_only"},
        "origin": "derived",
        "proposedBy": [],
        "sources": [
            {
                "sourceType": "learning_unit",
                "revision": "rev-1",
                "locator": {
                    "documentId": "doc-1",
                    "learningUnitId": "unit-1",
                    "chunkIds": ["chunk-2"],
                },
            }
        ],
    },
    {
        "id": "concept-diagonal",
        "label": "相似对角化",
        "description": None,
        "status": "unconfirmed",
        "confirmed": False,
        "uncertainty": {"state": "unconfirmed", "basis": "candidate_only"},
        "origin": "derived",
        "proposedBy": [],
        "sources": [
            {
                "sourceType": "note",
                "revision": 2,
                "locator": {"noteId": "note-1", "field": "heading", "index": 2},
            }
        ],
    },
    {
        "id": "concept-untouched",
        "label": "矩阵范数",
        "description": None,
        "status": "unconfirmed",
        "confirmed": False,
        "uncertainty": {"state": "unconfirmed", "basis": "candidate_only"},
        "origin": "proposed",
        "proposedBy": ["learner"],
        "sources": [],
    },
]

OBJECTIVE_VERSION = {
    "id": "ov-1",
    "action_text": "回忆特征值定义",
    "content_text": "掌握特征值",
    "condition_json": "{}",
    "criterion_json": json.dumps(
        {
            "type": "retrieval_text_set_v1",
            "responseMode": "text",
            "completion": "all_required",
            "requiredElements": [
                {"id": "r1", "acceptedTexts": ["特征值定义"]}
            ],
        },
        ensure_ascii=False,
    ),
    "grounding": {
        "sources": [
            {
                "documentId": "doc-1",
                "contentRevisionId": "rev-1",
                "learningUnitId": "unit-1",
                "chunkId": "chunk-2",
            }
        ]
    },
}

OBSERVATIONS = [
    {
        "id": "obs-wrong",
        "activityId": "act-question-eigenvalue",
        "resourceRef": {"kind": "practice", "id": "pack-1", "revision": None},
        "sourceType": "app_observed",
        "method": "self_check",
        "hintUsed": True,
        "occurredAt": "2026-01-02T10:00:00+00:00",
        "observedRevision": None,
        "body": "特征值 作答错误",
        "details": {
            "threadId": "thread-1",
            "objectiveVersionId": "ov-1",
            "prompt": "判断特征值的定义",
            "result": "wrong",
            "judged": True,
        },
    },
    {
        "id": "obs-correct",
        "activityId": "act-question-eigenvector",
        "resourceRef": {"kind": "practice", "id": "pack-2", "revision": None},
        "sourceType": "app_observed",
        "method": "self_check",
        "hintUsed": False,
        "occurredAt": "2026-01-02T09:00:00+00:00",
        "observedRevision": None,
        "body": "特征向量 作答正确",
        "details": {
            "threadId": "thread-1",
            "objectiveVersionId": "ov-1",
            "prompt": "写出特征向量的定义",
            "result": "correct",
            "judged": True,
        },
    },
    {
        "id": "obs-diagonal",
        "activityId": "act-learning-diagonal",
        "resourceRef": {"kind": "lesson", "id": "unit-x", "revision": None},
        "sourceType": "app_observed",
        "method": "self_check",
        "hintUsed": False,
        "occurredAt": "2026-01-02T08:00:00+00:00",
        "observedRevision": None,
        "body": "正在理解相似对角化",
        "details": {
            "threadId": "thread-1",
            "objectiveVersionId": "ov-1",
            "prompt": "相似对角化 学习记录",
            "result": "correct",
            "judged": False,
        },
    },
]

ACTIVITIES = [
    {
        "id": "act-question-eigenvalue",
        "activityKind": "practice",
        "title": "练习特征值",
        "status": "completed",
        "startedAt": "2026-01-02T09:50:00+00:00",
        "endedAt": "2026-01-02T10:05:00+00:00",
        "resources": [{"kind": "practice", "id": "pack-1", "revision": None}],
        "goalIds": [],
    },
    {
        "id": "act-explain-eigenvector",
        "activityKind": "teaching",
        "title": "讲解特征向量",
        "status": "completed",
        "startedAt": "2026-01-02T08:10:00+00:00",
        "endedAt": "2026-01-02T08:20:00+00:00",
        "resources": [{"kind": "document", "id": "doc-1", "revision": None}],
        "goalIds": [],
    },
    {
        "id": "act-diagram-eigenvector",
        "activityKind": "reading",
        "title": "图解特征向量",
        "status": "completed",
        "startedAt": "2026-01-02T08:20:00+00:00",
        "endedAt": "2026-01-02T08:30:00+00:00",
        "resources": [{"kind": "openui", "id": "openui-1", "revision": None}],
        "goalIds": [],
    },
    {
        "id": "act-question-eigenvector",
        "activityKind": "practice",
        "title": "题目特征向量",
        "status": "completed",
        "startedAt": "2026-01-02T08:40:00+00:00",
        "endedAt": "2026-01-02T09:10:00+00:00",
        "resources": [{"kind": "practice", "id": "pack-2", "revision": None}],
        "goalIds": [],
    },
    {
        "id": "act-review-eigenvector",
        "activityKind": "review",
        "title": "复习特征向量",
        "status": "completed",
        "startedAt": "2026-01-02T09:20:00+00:00",
        "endedAt": "2026-01-02T09:30:00+00:00",
        "resources": [{"kind": "review", "id": "review-1", "revision": None}],
        "goalIds": [],
    },
    {
        "id": "act-learning-diagonal",
        "activityKind": "reading",
        "title": "正在学习相似对角化",
        "status": "active",
        "startedAt": "2026-01-02T08:00:00+00:00",
        "endedAt": None,
        "resources": [{"kind": "lesson", "id": "unit-x", "revision": None}],
        "goalIds": [],
    },
]


def _by_label(result: dict, label: str) -> dict:
    matches = [item for item in result["concepts"] if item["label"] == label]
    assert len(matches) == 1
    return matches[0]


def _build() -> dict:
    return overlays.build_concept_overlay_projection(
        workspace=WORKSPACE,
        concepts=CONCEPTS,
        objective_version_id="ov-1",
        objective_version=OBJECTIVE_VERSION,
        observations=OBSERVATIONS,
        activities=ACTIVITIES,
    )


def test_fixture_derives_four_states_with_basis_and_never_claims_mastery() -> None:
    result = _build()
    assert result["projectionVersion"] == "concept_overlay_projection_v1"
    assert result["workspace"] == WORKSPACE
    assert result["readOnly"] is True
    assert result["writesFormalFacts"] is False
    assert result["stamp"].startswith("sha256:")
    assert result["limitations"]

    expected = {
        "特征值": ("difficulty", "存在困难"),
        "特征向量": ("touched", "已接触"),
        "相似对角化": ("learning", "正在学习"),
        "矩阵范数": ("untouched", "待学习"),
    }
    for label, (state, state_label) in expected.items():
        concept = _by_label(result, label)
        assert concept["state"] == state
        assert concept["stateLabel"] == state_label
        assert concept["stateBasis"]["basis"]
        assert "不代表掌握" in concept["stateBasis"]["limitations"][0]
        assert concept["limitations"] == [
            "近期表现只列观察记录事实，不直接给出掌握结论"
        ]

    difficulty = _by_label(result, "特征值")
    facts = difficulty["stateBasis"]["facts"]
    assert any(fact["fact"] == "hint_used" for fact in facts)
    assert any(
        fact["fact"] == "result" and fact["value"] == "wrong" for fact in facts
    )
    untouched = _by_label(result, "矩阵范数")
    assert untouched["stateBasis"]["facts"] == []


def test_fixture_associates_each_concept_with_objective_and_basis() -> None:
    result = _build()
    assert result["objective"] == {
        "objectiveVersionId": "ov-1",
        "available": True,
        "actionText": "回忆特征值定义",
        "contentText": "掌握特征值",
        "criterionAcceptedTexts": ["特征值定义"],
        "basis": "thread.objectiveVersionId",
    }
    definitions = _by_label(result, "特征值")["objective"]
    assert definitions["associated"] is True
    assert definitions["match"] == "definition"
    assert "contentText" in definitions["matchedFields"]
    assert "Objective 定义" in definitions["basis"]

    grounding = _by_label(result, "特征向量")["objective"]
    assert grounding["associated"] is True
    assert grounding["match"] == "grounding"
    assert "grounding.learningUnitId" in grounding["matchedFields"]

    evidence = _by_label(result, "相似对角化")["objective"]
    assert evidence["match"] == "evidence"
    assert evidence["matchedFields"] == ["observation:obs-diagonal"]

    pointer = _by_label(result, "矩阵范数")["objective"]
    assert pointer["associated"] is True
    assert pointer["match"] == "workspace_pointer"
    assert pointer["matchedFields"] == []


def test_fixture_distinguishes_activity_types_and_next_activity_alignment() -> None:
    result = _build()
    eigenvector = _by_label(result, "特征向量")
    activities = eigenvector["activities"]
    assert {item["activityKind"] for item in activities} == {
        "teaching",
        "reading",
        "practice",
        "review",
    }
    assert {item["activityType"] for item in activities} == {
        "explanation",
        "diagram",
        "question",
        "review",
    }
    assert {item["activityTypeLabel"] for item in activities} == {
        "讲解",
        "图解",
        "题目",
        "复习",
    }
    diagram = next(item for item in activities if item["activityType"] == "diagram")
    assert diagram["activityTypeBasis"] == {
        "activityKind": "reading",
        "resourceKinds": ["openui"],
        "rule": "resource_openui",
    }
    for item in activities:
        assert item["matchBasis"]

    expected_next = {
        "特征值": ("review", "review", "复习"),
        "特征向量": ("practice", "question", "题目"),
        "相似对角化": ("practice", "question", "题目"),
        "矩阵范数": ("reading", "explanation", "讲解"),
    }
    for label, (kind, activity_type, type_label) in expected_next.items():
        entry = _by_label(result, label)["nextActivity"]
        assert entry["activityKind"] == kind
        assert entry["activityType"] == activity_type
        assert entry["activityTypeLabel"] == type_label
        assert entry["objectiveVersionId"] == "ov-1"
        assert entry["objectiveAligned"] is True
        assert entry["basis"].startswith("state=")
    assert _by_label(result, "特征值")["nextActivity"]["resource"] == {
        "kind": "lesson",
        "id": "unit-1",
        "revision": "rev-1",
    }


def test_fixture_recent_evidence_shows_only_performance_facts() -> None:
    result = _build()
    difficulty = _by_label(result, "特征值")
    evidence = difficulty["recentEvidence"]
    assert len(evidence) == 1
    fact = evidence[0]
    assert fact["observationId"] == "obs-wrong"
    assert fact["hintUsed"] is True
    assert fact["result"] == "wrong"
    assert fact["judged"] is True
    assert fact["capabilityConclusion"] is None
    assert fact["matchBasis"] == ["observation_prompt_label"]
    forbidden = ("master", "score", "proficiency", "mastery")
    for key in fact:
        assert not any(token in key.casefold() for token in forbidden)

    touched = _by_label(result, "特征向量")
    evidence_ids = {item["observationId"] for item in touched["recentEvidence"]}
    assert evidence_ids == {"obs-correct"}
    correct = touched["recentEvidence"][0]
    assert correct["result"] == "correct"
    assert correct["hintUsed"] is False
    assert correct["capabilityConclusion"] is None


def test_fixture_without_objective_reports_no_association_or_alignment() -> None:
    result = overlays.build_concept_overlay_projection(
        workspace=WORKSPACE,
        concepts=CONCEPTS,
        objective_version_id=None,
        objective_version=None,
        observations=[],
        activities=[],
    )
    assert result["objective"]["objectiveVersionId"] is None
    assert result["objective"]["available"] is False
    assert result["objective"]["basis"] == "workspace_has_no_objective_version"
    for concept in result["concepts"]:
        assert concept["state"] == "untouched"
        assert concept["objective"]["associated"] is False
        assert concept["objective"]["match"] == "none"
        assert concept["nextActivity"]["objectiveVersionId"] is None
        assert concept["nextActivity"]["objectiveAligned"] is False
