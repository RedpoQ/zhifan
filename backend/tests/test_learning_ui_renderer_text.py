"""The text renderer's fallback content, measured by its owner (#1175).

What these cases hold down:

* the measured text is ``explainer_fallback``'s own composition — the summary
  and the steps, never the text alternative — so a fallback whose own steps
  carry the concept is complete, and one whose summary does not carry it is not
  rescued by its alternative. Both counterexamples are compared against the
  owner's own answer, not against a number written here;
* the blocks are ``build_fallback_blocks``' output, verbatim;
* a caller with nothing to measure is refused instead of being handed the
  owner's ``text_alternative:missing`` as if the text had lost content;
* a selection refuses text that is not the owner's verdict, and the verdict
  itself refuses a report missing one of the owner's keys.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.services import (
    explainer_fallback,
    learning_ui_contract as contract,
    learning_ui_renderer as renderer,
    learning_ui_renderer_text as text_module,
)


def _identity() -> renderer.RendererIdentity:
    return renderer.RendererIdentity(
        activity=contract.ActivityIdentity(
            activity_id="act_1", activity_kind="reading", objective_id="obj_1"
        ),
        revision=contract.RevisionBinding(artifact_id="art_1", revision=3),
        learner_action=contract.LearnerAction(
            action=contract.SUBMIT_ACTION,
            component_id="answer_1",
            component_schema_ref=contract.ANSWER_SCHEMA_REF,
            submission_owner=contract.SUBMISSION_OWNER,
            submission_entry=contract.SUBMISSION_ENTRY,
        ),
    )


def _owner_verdict(
    summary: str,
    points: list[str],
    *,
    text_alternative: str | None = None,
    required_concepts: list[str] | None = None,
) -> dict[str, Any]:
    return explainer_fallback.assess_fallback_completeness(
        explainer_fallback.answer_fallback_text(
            {
                "summaryMarkdown": summary,
                "steps": [{"text": point} for point in points],
            }
        ),
        text_alternative=text_alternative,
        required_concepts=required_concepts,
    )


def test_the_measured_text_is_the_owners_composition_not_a_second_one() -> None:
    summary = "根结点 8 分出左子树 3。"
    points = ["根结点 8"]
    alternative = "二叉搜索树，根结点 8，左子树 3，右子树 10"
    measured = text_module.text_fallback(
        summary, points, text_alternative=alternative
    )
    owner = _owner_verdict(summary, points, text_alternative=alternative)
    assert measured.completeness["complete"] == owner["complete"]
    assert measured.completeness["recall"] == owner["recall"]
    assert measured.completeness["missingConcepts"] == owner["missingConcepts"]
    assert measured.complete is False
    assert "右子树 10" in measured.completeness["missingConcepts"]


def test_a_concept_its_own_steps_carry_is_not_missing() -> None:
    measured = text_module.text_fallback(
        "开口向上", ["顶点在原点"], required_concepts=["顶点"]
    )
    owner = _owner_verdict(
        "开口向上", ["顶点在原点"], required_concepts=["顶点"]
    )
    assert measured.complete is True
    assert measured.completeness["missingConcepts"] == []
    assert measured.completeness["complete"] == owner["complete"]
    assert measured.completeness["recall"] == owner["recall"]


def test_the_blocks_and_the_verdict_are_the_owners_output() -> None:
    complete = text_module.text_fallback(
        "二次函数开口向上，顶点在原点。",
        ["a>0 时开口向上", "顶点在原点"],
        required_concepts=["开口向上", "顶点"],
    )
    assert [dict(block) for block in complete.blocks] == (
        explainer_fallback.build_fallback_blocks(
            "二次函数开口向上，顶点在原点。",
            ["a>0 时开口向上", "顶点在原点"],
            text_alternative=None,
        )
    )
    assert complete.complete is True
    selection = renderer.select_renderer(
        _identity(), chain=("text.markdown",), text=complete
    )
    assert selection.degraded is False
    assert selection.document()["text"]["complete"] is True
    assert selection.document()["activity"]["objectiveId"] == "obj_1"

    incomplete = text_module.text_fallback(
        "这条讲解只说了开口向下。",
        ["a<0 时开口向下"],
        required_concepts=["开口向上", "顶点"],
    )
    weak = renderer.select_renderer(
        _identity(), chain=("text.markdown",), text=incomplete
    )
    assert weak.degraded is True
    assert weak.fallback is not None
    assert weak.fallback.reason == renderer.TEXT_INCOMPLETE
    assert weak.fallback.diagnostic == incomplete.diagnostic
    assert weak.document()["text"]["missingConcepts"] == (
        incomplete.completeness["missingConcepts"]
    )
    assert incomplete.complete is False


def test_text_fallback_refuses_to_measure_nothing() -> None:
    with pytest.raises(renderer.LearningUIRendererError):
        text_module.text_fallback("只有摘要。", ["一步"])
    measured = text_module.text_fallback(
        "只有摘要。", ["一步"], text_alternative="只有摘要。一步"
    )
    assert measured.completeness["threshold"] == (
        explainer_fallback.FALLBACK_COMPLETENESS_THRESHOLD
    )
    assert measured.completeness["textAlternative"] == "只有摘要。一步"
    assert measured.complete is True
    with pytest.raises(renderer.LearningUIRendererError):
        text_module.text_fallback("摘要", "一步")  # type: ignore[arg-type]
    with pytest.raises(renderer.LearningUIRendererError):
        text_module.text_fallback("摘要", [1])  # type: ignore[list-item]


def test_a_selection_refuses_text_that_is_not_the_owners_verdict() -> None:
    with pytest.raises(renderer.LearningUIRendererError):
        renderer.select_renderer(
            _identity(), chain=("text.markdown",), text={"blocks": [], "complete": True}
        )
    with pytest.raises(renderer.LearningUIRendererError):
        text_module.TextFallback(blocks=({"id": "el_summary"},), completeness={})
    with pytest.raises(renderer.LearningUIRendererError):
        text_module.TextFallback(
            blocks=({"id": "el_summary"},),
            completeness={
                "complete": True,
                "recall": 1.0,
                "diagnostic": "complete",
                "missingConcepts": [],
            },
        )
