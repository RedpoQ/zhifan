"""Pure deterministic Learning Workspace matching behavior."""
from __future__ import annotations

from app.services import learning_workspace_matching as matching


def _candidate(
    identifier: str,
    *,
    title: str | None = None,
    problem_statement: str = "",
    source_ref: dict | None = None,
    updated_at: str = "2026-01-01T00:00:00+00:00",
    revision: int = 1,
) -> dict:
    return {
        "threadId": identifier,
        "title": title,
        "problemStatement": problem_statement,
        "revision": revision,
        "sourceRef": source_ref,
        "updatedAt": updated_at,
    }


def test_title_normalization_is_deterministic_for_case_width_space_and_punctuation() -> None:
    assert matching.normalize_workspace_title("  Ｌｉｎｅａｒ  Algebra！！ ") == "linearalgebra"
    assert matching.normalize_workspace_title("分数：方程？") == "分数方程"
    assert matching.normalize_workspace_title("A-B_C") == "abc"
    assert matching.normalize_workspace_title(None) == ""
    assert matching.workspace_title_key(None, "  Função  ") == "função"
    assert matching.workspace_title_key("", "  Goal  ") == "goal"


def test_exact_normalized_title_matches_with_basis_and_never_fuzzy_matches() -> None:
    candidate = _candidate("thread-1", title="线性代数！", problem_statement="复习特征值")

    matched = matching.match_workspace_candidates(
        title="  线性代数  ",
        problem_statement="另一段课题",
        candidates=[candidate],
    )
    assert matched["normalizedTitle"] == "线性代数"
    assert matched["requiresConfirmation"] is True
    assert matched["autoMerge"] is False
    assert matched["autoReuse"] is False
    assert matched["candidates"] == [
        {
            "threadId": "thread-1",
            "title": "线性代数！",
            "problemStatement": "复习特征值",
            "revision": 1,
            "sourceRef": None,
            "updatedAt": "2026-01-01T00:00:00+00:00",
            "matchBasis": [
                {"kind": "normalized_title", "value": "线性代数"}
            ],
        }
    ]

    for similar in ("线性代数的应用", "代数", "线性"):
        result = matching.match_workspace_candidates(
            title=similar,
            problem_statement="",
            candidates=[candidate],
        )
        assert result["candidates"] == []
        assert result["requiresConfirmation"] is False


def test_problem_statement_is_the_title_key_when_title_is_absent() -> None:
    candidate = _candidate("thread-1", title=None, problem_statement="准备实验报告汇报")

    result = matching.match_workspace_candidates(
        title=None,
        problem_statement="准备实验报告汇报",
        candidates=[candidate],
    )
    assert [item["threadId"] for item in result["candidates"]] == ["thread-1"]
    assert result["candidates"][0]["matchBasis"][0]["kind"] == "normalized_title"


def test_document_unit_source_anchor_matches_without_title_and_ignores_revision() -> None:
    candidate = _candidate(
        "thread-doc",
        title="图 3",
        problem_statement="摘要",
        source_ref={
            "documentId": "doc-1",
            "learningUnitId": "unit-1",
            "contentRevisionId": "rev-1",
        },
    )

    result = matching.match_workspace_candidates(
        title="完全不同的标题",
        problem_statement="另一个课题",
        source={
            "documentId": "doc-1",
            "learningUnitId": "unit-1",
            "chunkId": "chunk-9",
            "contentRevisionId": "rev-2",
        },
        candidates=[candidate],
    )
    assert result["sourceAnchor"] == {
        "kind": "document_unit",
        "documentId": "doc-1",
        "learningUnitId": "unit-1",
        "chunkId": "chunk-9",
    }
    assert result["candidates"][0]["matchBasis"] == [
        {
            "kind": "source_anchor",
            "anchor": {
                "kind": "document_unit",
                "documentId": "doc-1",
                "learningUnitId": "unit-1",
            },
        }
    ]

    other = matching.match_workspace_candidates(
        title="图 3",
        problem_statement="摘要",
        source={"documentId": "doc-2", "learningUnitId": "unit-1"},
        candidates=[candidate],
    )
    assert [item["threadId"] for item in other["candidates"]] == ["thread-doc"]
    assert other["candidates"][0]["matchBasis"] == [
        {"kind": "normalized_title", "value": "图3"}
    ]


def test_conversation_anchor_matches_by_exact_conversation_id() -> None:
    candidate = _candidate(
        "thread-conversation",
        problem_statement="从对话开始",
        source_ref={"conversationId": "conversation-1"},
    )

    matched = matching.match_workspace_candidates(
        title="新的意图",
        problem_statement="课题",
        source={"conversationId": "conversation-1"},
        candidates=[candidate],
    )
    assert [item["threadId"] for item in matched["candidates"]] == [
        "thread-conversation"
    ]
    assert matched["candidates"][0]["matchBasis"][0] == {
        "kind": "source_anchor",
        "anchor": {"kind": "conversation", "conversationId": "conversation-1"},
    }

    missing = matching.match_workspace_candidates(
        title="新的意图",
        problem_statement="课题",
        source={"conversationId": "conversation-2"},
        candidates=[candidate],
    )
    assert missing["candidates"] == []


def test_both_bases_and_multiple_candidates_are_returned_deterministically() -> None:
    candidates = [
        _candidate(
            "thread-title-only",
            title="分数方程",
            problem_statement="整理",
            updated_at="2026-01-03T00:00:00+00:00",
        ),
        _candidate(
            "thread-both",
            title="分数方程",
            problem_statement="整理",
            source_ref={"documentId": "doc-1", "learningUnitId": "unit-1"},
            updated_at="2026-01-01T00:00:00+00:00",
        ),
        _candidate(
            "thread-unrelated",
            title="几何证明",
            problem_statement="整理",
            updated_at="2026-01-04T00:00:00+00:00",
        ),
    ]
    source = {"documentId": "doc-1", "learningUnitId": "unit-1"}

    forward = matching.match_workspace_candidates(
        title="分数 方程",
        problem_statement="整理",
        source=source,
        candidates=candidates,
    )
    backward = matching.match_workspace_candidates(
        title="分数 方程",
        problem_statement="整理",
        source=source,
        candidates=list(reversed(candidates)),
    )
    assert forward == backward
    assert [item["threadId"] for item in forward["candidates"]] == [
        "thread-both",
        "thread-title-only",
    ]
    assert [part["kind"] for part in forward["candidates"][0]["matchBasis"]] == [
        "source_anchor",
        "normalized_title",
    ]

    limited = matching.match_workspace_candidates(
        title="分数 方程",
        problem_statement="整理",
        source=source,
        candidates=candidates,
        limit=1,
    )
    assert [item["threadId"] for item in limited["candidates"]] == ["thread-both"]


def test_empty_intent_matches_nothing_even_with_empty_candidate_title() -> None:
    result = matching.match_workspace_candidates(
        title="  ！！！  ",
        problem_statement="",
        candidates=[_candidate("thread-empty", title=None, problem_statement="！！！")],
    )
    assert result["normalizedTitle"] == ""
    assert result["candidates"] == []
