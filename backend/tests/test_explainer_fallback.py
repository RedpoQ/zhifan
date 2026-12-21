"""Text-alternative contract and fallback completeness gate (#1066)."""
from __future__ import annotations

import json

import pytest

from app.services import explainer_fallback, interactive_explainer_service as explainer
from app.services.explainer_fallback import (
    FALLBACK_COMPLETENESS_THRESHOLD,
    apply_fallback_fields,
    assess_fallback_completeness,
    build_fallback_blocks,
    parse_text_alternative,
)

PLAN = {
    "needed": True,
    "type": "inline_svg",
    "medium": "inline_svg",
    "genre": "树/层级关系图",
    "rationale": "二叉搜索树的父子结点关系用节点连线比纯文字更清楚。",
    "learningIntent": "看懂根结点、左子树与右子树之间的层级关系。",
}

SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 720 420">'
    '<rect x="10" y="10" width="80" height="40" fill="#eff6ff" stroke="#1d4ed8"></rect>'
    "</svg>"
)

TEXT_ALTERNATIVE = "二叉搜索树根结点 8 分出左子树 3 与右子树 10。"


def test_parse_text_alternative_accepts_trimmed_text_and_reports_missing_blank() -> None:
    assert parse_text_alternative("  " + TEXT_ALTERNATIVE + "\n") == TEXT_ALTERNATIVE
    assert parse_text_alternative(None) is None
    assert parse_text_alternative("   ") is None
    with pytest.raises(ValueError):
        parse_text_alternative(123)
    with pytest.raises(ValueError):
        parse_text_alternative("x" * (explainer_fallback.MAX_TEXT_ALTERNATIVE_LENGTH + 1))


def test_completeness_gate_meets_threshold_and_reports_missing_concepts() -> None:
    concepts = ["二叉搜索树", "根结点 8", "左子树 3", "右子树 10"]
    complete = assess_fallback_completeness(TEXT_ALTERNATIVE, required_concepts=concepts)
    assert FALLBACK_COMPLETENESS_THRESHOLD == 0.9
    assert complete["complete"] is True
    assert complete["recall"] == 1.0
    assert complete["missingConcepts"] == []

    degraded = assess_fallback_completeness(
        "根结点 8 分出左子树 3。", required_concepts=concepts
    )
    assert degraded["complete"] is False
    assert degraded["recall"] < 0.9
    assert degraded["missingConcepts"] == ["二叉搜索树", "右子树 10"]
    assert degraded["diagnostic"] == "fallback:incomplete"

    missing = assess_fallback_completeness("根结点 8", text_alternative=None)
    assert missing["complete"] is False
    assert missing["diagnostic"] == "text_alternative:missing"
    empty = assess_fallback_completeness("根结点 8", text_alternative="  ")
    assert empty["complete"] is False
    assert empty["diagnostic"] == "text_alternative:empty"


def test_fallback_blocks_project_text_alternative_between_summary_and_steps() -> None:
    blocks = build_fallback_blocks(
        "## 标题\n\n摘要。",
        ["根结点 8", "左子树 3"],
        text_alternative=TEXT_ALTERNATIVE,
    )
    assert [block["id"] for block in blocks] == [
        "el_summary",
        "el_text_alternative",
        "el_steps",
    ]
    assert blocks[1]["props"]["text"] == TEXT_ALTERNATIVE
    legacy = build_fallback_blocks("摘要。", ["要点"])
    assert [block["id"] for block in legacy] == ["el_summary", "el_steps"]


def test_apply_fallback_fields_accepts_pure_text_without_text_alternative() -> None:
    answer = apply_fallback_fields(
        {
            "summaryMarkdown": "## 定义\n\n概念说明。",
            "steps": [{"text": "概念含义。"}],
        },
        text_alternative=None,
        visualization={"needed": False},
    )
    assert answer["textAlternative"] is None
    assert answer["fallbackComplete"] is True
    assert answer["fallbackMissingConcepts"] == []


def test_svg_answer_requires_and_projects_text_alternative() -> None:
    response = {
        "title": "二叉搜索树",
        "summaryMarkdown": "## 二叉搜索树\n\n" + TEXT_ALTERNATIVE,
        "textAlternative": TEXT_ALTERNATIVE,
        "complexity": "interactive",
        "steps": [],
        "svg": SVG,
        "visualization": PLAN,
    }
    parsed = explainer._parse_model_response(json.dumps(response, ensure_ascii=False))
    assert parsed["textAlternative"] == TEXT_ALTERNATIVE
    assert parsed["fallbackComplete"] is True
    assert parsed["fallbackRecall"] == 1.0
    assert parsed["fallbackMissingConcepts"] == []

    missing = explainer._parse_model_response(
        json.dumps({k: v for k, v in response.items() if k != "textAlternative"}, ensure_ascii=False)
    )
    assert missing["textAlternative"] is None
    assert missing["fallbackComplete"] is False
    assert missing["fallbackDiagnostic"] == "text_alternative:missing"

    blank = explainer._parse_model_response(
        json.dumps({**response, "textAlternative": "   "}, ensure_ascii=False)
    )
    assert blank["textAlternative"] is None
    assert blank["fallbackComplete"] is False


def test_degraded_svg_keeps_text_alternative_and_old_response_stays_readable() -> None:
    response = {
        "title": "二叉搜索树",
        "summaryMarkdown": "## 二叉搜索树\n\n" + TEXT_ALTERNATIVE,
        "textAlternative": TEXT_ALTERNATIVE,
        "complexity": "interactive",
        "steps": [{"label": "要点", "text": "根结点 8 分出左右子树。", "page": None}],
        "svg": SVG.replace("</svg>", "<script>alert(1)</script></svg>"),
        "visualization": PLAN,
    }
    parsed = explainer._parse_model_response(json.dumps(response, ensure_ascii=False))
    assert parsed["demoShape"] == "steps"
    assert parsed["demoFallbackReason"] == "svg:rejected"
    assert parsed["textAlternative"] == TEXT_ALTERNATIVE
    assert parsed["fallbackComplete"] is True
    assert parsed["fallbackMissingConcepts"] == []

    legacy = explainer._parse_model_response(
        json.dumps(
            {
                "title": "旧响应",
                "summaryMarkdown": "## 旧响应\n\n仍可阅读。",
                "complexity": "static_card",
                "steps": [{"label": "定义", "text": "旧文字讲解。", "page": None}],
            },
            ensure_ascii=False,
        )
    )
    assert legacy["textAlternative"] is None
    assert legacy["steps"][0]["text"] == "旧文字讲解。"
    assert legacy["fallbackComplete"] is True

    pure = explainer._parse_model_response(
        json.dumps(
            {
                "title": "纯定义",
                "summaryMarkdown": "## 纯定义\n\n概念说明。",
                "complexity": "static_card",
                "steps": [{"label": "定义", "text": "概念含义。", "page": None}],
                "visualization": {
                    "needed": False,
                    "type": "none",
                    "medium": "none",
                    "genre": "纯定义",
                    "rationale": "纯定义不需要图解。",
                    "learningIntent": "理解定义。",
                },
            },
            ensure_ascii=False,
        )
    )
    assert pure["fallbackComplete"] is True

def test_degraded_answer_reports_missing_concepts_from_explicit_alternative() -> None:
    response = {
        "title": "二叉搜索树",
        "summaryMarkdown": "## 二叉搜索树\n\n根结点 8 分出左右子树。",
        "textAlternative": "根结点 8，叶结点链表。",
        "complexity": "interactive",
        "steps": [{"label": "要点", "text": "根结点 8 分出左右子树。", "page": None}],
        "svg": SVG.replace("</svg>", "<script>alert(1)</script></svg>"),
        "visualization": PLAN,
    }
    parsed = explainer._parse_model_response(json.dumps(response, ensure_ascii=False))
    assert parsed["demoFallbackReason"] == "svg:rejected"
    assert parsed["fallbackComplete"] is False
    assert parsed["fallbackRecall"] < 0.9
    assert "叶结点链表" in parsed["fallbackMissingConcepts"]
    assert parsed["fallbackDiagnostic"] == "fallback:incomplete"

def test_natural_paraphrase_is_not_a_false_negative_while_true_gaps_remain() -> None:
    alternative = "二叉搜索树，根结点 8，左子树 3，右子树 10"
    paraphrase = "这棵二叉查找树的根节点是 8，左孩子为 3，右孩子为 10。"
    report = assess_fallback_completeness(paraphrase, text_alternative=alternative)
    assert report["complete"] is True
    assert report["recall"] == 1.0
    assert report["missingConcepts"] == []
    assert report["degraded"] is False
    assert report["reason"] is None
    assert report["textAlternative"] == alternative

    partial = assess_fallback_completeness(
        "根结点 8 分出左子树 3。", text_alternative=alternative
    )
    assert partial["complete"] is False
    assert "右子树 10" in partial["missingConcepts"]
    assert partial["degraded"] is True
    assert partial["reason"] == "fallback:incomplete"


def test_degraded_fallback_exposes_structured_fields_without_visual_claims() -> None:
    answer = apply_fallback_fields(
        {
            "title": "二叉搜索树",
            "summaryMarkdown": "## 二叉搜索树\n\n图中根结点 8 分出左右子树。拖动滑块查看曲线。",
            "steps": [{"label": "要点", "text": "拖动滑块查看曲线变化。", "page": None}],
            "demoShape": "steps",
            "demoFallbackReason": "svg:rejected",
        },
        text_alternative="图中根结点 8 分出左子树 3。拖动滑块查看曲线。",
        visualization=PLAN,
    )
    assert answer["degraded"] is True
    assert answer["reason"] == "svg:rejected"
    assert answer["textAlternative"] is not None
    assert "根结点 8" in answer["textAlternative"]
    assert "图中" not in answer["textAlternative"]
    assert "拖动" not in answer["textAlternative"]
    assert "图中" not in answer["summaryMarkdown"]
    assert "拖动" not in answer["steps"][0]["text"]


def test_healthy_visual_reports_not_degraded_and_projection_carries_fields() -> None:
    response = {
        "title": "二叉搜索树",
        "summaryMarkdown": "## 二叉搜索树\n\n" + TEXT_ALTERNATIVE,
        "textAlternative": TEXT_ALTERNATIVE,
        "complexity": "interactive",
        "steps": [],
        "svg": SVG,
        "visualization": PLAN,
    }
    parsed = explainer._parse_model_response(json.dumps(response, ensure_ascii=False))
    assert parsed["degraded"] is False
    assert parsed["reason"] is None
    assert parsed["textAlternative"] == TEXT_ALTERNATIVE

    from app.services import explainer_projection

    degraded_view = {
        "document": {
            "complexity": "static_card",
            "summaryMarkdown": "## 二叉搜索树\n\n根结点 8 分出左右子树。",
            "html": "",
            "fallbackBlocks": [],
            "stateSnapshotTemplate": explainer.SNAPSHOT_TEMPLATE,
            "provenance": "model",
            "demoShape": "steps",
            "demoFallbackReason": "svg:rejected",
            "textAlternative": TEXT_ALTERNATIVE,
        }
    }
    wired = explainer_projection.wire_document(degraded_view)
    assert wired["degraded"] is True
    assert wired["reason"] == "svg:rejected"
    assert wired["textAlternative"] == TEXT_ALTERNATIVE

    healthy = explainer_projection.wire_document(
        {
            "document": {
                **degraded_view["document"],
                "demoFallbackReason": None,
            }
        }
    )
    assert healthy["degraded"] is False
    assert healthy["reason"] is None
    assert healthy["textAlternative"] == TEXT_ALTERNATIVE



def test_projection_reads_stored_structured_degradation_without_demo_reason() -> None:
    from app.services import explainer_projection

    wired = explainer_projection.wire_document(
        {
            "document": {
                "complexity": "static_card",
                "summaryMarkdown": "根结点 8 分出左右子树。",
                "html": "",
                "fallbackBlocks": [],
                "provenance": "model",
                "degraded": True,
                "reason": "fallback:incomplete",
                "textAlternative": "根结点 8，左右子树。",
            }
        }
    )
    assert wired["degraded"] is True
    assert wired["reason"] == "fallback:incomplete"
    assert wired["demoFallbackReason"] is None
    assert wired["textAlternative"] == "根结点 8，左右子树。"
