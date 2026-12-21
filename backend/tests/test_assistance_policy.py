"""Offline tests for the deterministic assistance-policy prototype."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services.agent.teaching_decision_types import (
    BlockageCause,
    HelpLevel,
    ImmediateIntent,
)
from app.services.assistance_artifact_contract import (
    AssistanceContractError,
    LearnerOutputSlot,
    LearnerOutputSubmission,
    parse_assistance_contract,
    parse_learner_output_slot,
    parse_learner_output_submission,
    reveal_is_allowed,
    validate_assisted_explainer_document,
    validate_learner_output_against_slot,
)
from app.services.assistance_policy import (
    AssistanceBasis,
    AssistanceCondition,
    AssistancePolicyConfig,
    AttemptEvidence,
    AttemptResult,
    LearnerOutputKind,
    MediaForm,
    evaluate_assistance_policy,
)
from app.services.explainer_demo_contract import (
    DEMO_SHAPE_MECHANISM,
    DEMO_SHAPE_STEPS,
    DEMO_SHAPE_SVG,
)
from app.services.explainer_demo_templates import (
    SNAPSHOT_TEMPLATE,
    render_mechanism_html,
    render_steps_html,
)
from app.services.explainer_document import validate_explainer_document
from app.services.explainer_svg_visualization import render_svg_visualization_html


def _attempt(
    result: AttemptResult, condition: AssistanceCondition = AssistanceCondition.UNKNOWN
) -> AttemptEvidence:
    return AttemptEvidence(result=result, assistance=condition)


def _svg_document() -> dict:
    html = render_svg_visualization_html(
        title="样例图解",
        summary="先预测再核对。",
        svg=(
            '<svg viewBox="0 0 120 40">'
            '<rect x="1" y="1" width="20" height="10" fill="#fff"/>'
            "</svg>"
        ),
        snapshot_template=SNAPSHOT_TEMPLATE,
    )
    return {
        "complexity": "interactive",
        "materialScope": "none",
        "summaryMarkdown": "先预测再核对。",
        "html": html,
        "fallbackBlocks": [],
        "stateSnapshotTemplate": SNAPSHOT_TEMPLATE,
        "provenance": "model",
        "demoShape": DEMO_SHAPE_SVG,
        "demoShapeVersion": 6,
        "visualization": {
            "needed": True,
            "type": "inline_svg",
            "medium": "svg",
            "genre": "关系",
            "rationale": "测试。",
            "learningIntent": "核对。",
        },
    }


def _demo_document() -> dict:
    demo = {
        "shape": "mechanism",
        "participants": [{"id": "a", "name": "甲"}, {"id": "b", "name": "乙"}],
        "messages": [
            {"from": "a", "to": "b", "label": "请求"},
            {"from": "b", "to": "a", "label": "响应"},
        ],
        "states": [{"after": 2, "values": {"a": "完成", "b": "完成"}}],
    }
    html = render_mechanism_html(
        title="交互演示",
        summary="先预测再观察。",
        demo=demo,
        snapshot_template=SNAPSHOT_TEMPLATE,
    )
    return {
        "complexity": "interactive",
        "materialScope": "none",
        "summaryMarkdown": "先预测再观察。",
        "html": html,
        "fallbackBlocks": [],
        "stateSnapshotTemplate": SNAPSHOT_TEMPLATE,
        "provenance": "model",
        "demoShape": DEMO_SHAPE_MECHANISM,
        "demoShapeVersion": 6,
        "visualization": {
            "needed": True,
            "type": "mechanism",
            "medium": "demo",
            "genre": "流程",
            "rationale": "测试。",
            "learningIntent": "观察。",
        },
    }


def _steps_document() -> dict:
    html = render_steps_html(
        title="步骤",
        summary="按步骤核对。",
        steps=[{"label": "第一步", "text": "先写解释。"}],
        snapshot_template=SNAPSHOT_TEMPLATE,
    )
    return {
        "complexity": "interactive",
        "materialScope": "none",
        "summaryMarkdown": "按步骤核对。",
        "html": html,
        "fallbackBlocks": [],
        "stateSnapshotTemplate": SNAPSHOT_TEMPLATE,
        "provenance": "model",
        "demoShape": DEMO_SHAPE_STEPS,
        "demoShapeVersion": 6,
    }


def _text_document() -> dict:
    return {
        "complexity": "static_card",
        "materialScope": "none",
        "summaryMarkdown": "先保留独立尝试。",
        "html": "",
        "fallbackBlocks": [],
        "stateSnapshotTemplate": SNAPSHOT_TEMPLATE,
        "provenance": "model",
        "demoShape": DEMO_SHAPE_STEPS,
        "demoShapeVersion": 6,
    }


def _assistance(
    *,
    media: MediaForm,
    help_level: HelpLevel = HelpLevel.KEY_KNOWLEDGE,
    learner_output: dict | None = None,
    enforcement: str = "immediate",
    withhold: bool = True,
    reasons: list[str] | None = None,
) -> dict:
    return {
        "formatVersion": 1,
        "policyVersion": "zhifan_assistance_policy_v1",
        "mediaForm": media.value,
        "helpLevel": help_level.value,
        "learnerOutput": learner_output,
        "revealEnforcement": enforcement,
        "withholdAnswer": withhold,
        "reasonCodes": reasons or ["sample"],
    }


def test_default_no_attempt_preserves_independent_attempt() -> None:
    decision = evaluate_assistance_policy(AssistanceBasis())
    assert decision.help_level is HelpLevel.WAIT
    assert decision.media_form is MediaForm.NONE
    assert decision.require_output_before_reveal is False
    assert decision.independence_claimed is False
    assert "no_attempt_evidence" in decision.reason_codes
    assert decision.reason_codes == tuple(sorted(set(decision.reason_codes)))


@pytest.mark.parametrize(
    ("intent", "level", "media", "gated"),
    [
        (ImmediateIntent.PAUSE_OR_STOP, HelpLevel.WAIT, MediaForm.NONE, False),
        (ImmediateIntent.DECLINE, HelpLevel.WAIT, MediaForm.NONE, False),
        (ImmediateIntent.SELF_ATTEMPT_FIRST, HelpLevel.WAIT, MediaForm.NONE, False),
        (ImmediateIntent.NO_HINTS, HelpLevel.WAIT, MediaForm.NONE, False),
        (
            ImmediateIntent.DIRECT_ANSWER,
            HelpLevel.FULL_DEMONSTRATION,
            MediaForm.STATIC_SVG,
            False,
        ),
        (ImmediateIntent.HINT_ONLY, HelpLevel.DIRECTIONAL_HINT, MediaForm.TEXT, False),
        (
            ImmediateIntent.STEP_BY_STEP,
            HelpLevel.PARTIAL_DEMONSTRATION,
            MediaForm.STATIC_SVG,
            False,
        ),
        (
            ImmediateIntent.ADVICE_ONLY,
            HelpLevel.KEY_KNOWLEDGE,
            MediaForm.STATIC_SVG,
            False,
        ),
    ],
)
def test_explicit_requests_are_honored_without_forced_prediction(
    intent: ImmediateIntent,
    level: HelpLevel,
    media: MediaForm,
    gated: bool,
) -> None:
    basis = AssistanceBasis(
        intent=intent,
        attempts=(_attempt(AttemptResult.WRONG),),
        renderable_media=frozenset({MediaForm.STATIC_SVG, MediaForm.TEXT}),
        plan_declared_media=MediaForm.STATIC_SVG,
    )
    decision = evaluate_assistance_policy(basis)
    assert decision.help_level is level
    assert decision.media_form is media
    assert decision.require_output_before_reveal is gated
    assert decision.independence_claimed is False


def test_evidence_rules_preserve_unknown_and_do_not_claim_independence() -> None:
    reviewed = AssistanceBasis(
        attempts=(_attempt(AttemptResult.WRONG), _attempt(AttemptResult.WRONG)),
        blockage_reviewed=True,
        blockage_cause=BlockageCause.UNDERSTANDING,
        renderable_media=frozenset({MediaForm.STATIC_SVG, MediaForm.TEXT}),
        plan_declared_media=MediaForm.STATIC_SVG,
    )
    decision = evaluate_assistance_policy(reviewed)
    assert decision.help_level is HelpLevel.KEY_KNOWLEDGE
    assert decision.media_form is MediaForm.STATIC_SVG
    assert decision.require_output_before_reveal is True
    assert decision.learner_output_kind is LearnerOutputKind.PREDICTION
    assert decision.withhold_answer is True
    assert decision.independence_claimed is False
    assert "app_record_only_not_independence_proof" in decision.reason_codes

    unknown = evaluate_assistance_policy(
        AssistanceBasis(
            attempts=(_attempt(AttemptResult.UNKNOWN),), blockage_reviewed=True
        )
    )
    assert unknown.help_level is HelpLevel.WAIT
    assert "unknown_or_skipped_result_preserved" in unknown.reason_codes

    single_wrong = evaluate_assistance_policy(
        AssistanceBasis(
            attempts=(_attempt(AttemptResult.WRONG),), blockage_reviewed=False
        )
    )
    assert single_wrong.help_level is HelpLevel.WAIT


def test_prediction_gate_is_only_for_agent_initiated_reveals() -> None:
    basis = AssistanceBasis(
        attempts=(_attempt(AttemptResult.WRONG), _attempt(AttemptResult.WRONG)),
        blockage_reviewed=True,
        blockage_cause=BlockageCause.PREREQUISITE_KNOWLEDGE,
        renderable_media=frozenset({MediaForm.STATIC_SVG, MediaForm.TEXT}),
        plan_declared_media=MediaForm.STATIC_SVG,
    )
    gated = evaluate_assistance_policy(
        basis, AssistancePolicyConfig(require_prediction_before_reveal=True)
    )
    assert gated.require_output_before_reveal is True
    assert gated.learner_output_kind is LearnerOutputKind.PREDICTION
    immediate = evaluate_assistance_policy(
        basis, AssistancePolicyConfig(require_prediction_before_reveal=False)
    )
    assert immediate.require_output_before_reveal is False
    assert immediate.learner_output_kind is None
    assert "immediate_reveal" in immediate.reason_codes

    explicit = evaluate_assistance_policy(
        AssistanceBasis(
            intent=ImmediateIntent.DIRECT_ANSWER,
            renderable_media=frozenset({MediaForm.STATIC_SVG}),
            plan_declared_media=MediaForm.STATIC_SVG,
        )
    )
    assert explicit.require_output_before_reveal is False
    assert "prediction_gate_not_applied_to_explicit_request" in explicit.reason_codes


def test_evidence_fading_uses_assistance_without_false_independence() -> None:
    base = {
        "renderable_media": frozenset({MediaForm.STATIC_SVG, MediaForm.TEXT}),
        "plan_declared_media": MediaForm.STATIC_SVG,
        "blockage_reviewed": False,
    }
    unaided = AssistanceBasis(
        attempts=(
            _attempt(AttemptResult.CORRECT, AssistanceCondition.CONFIRMED_UNAIDED),
        ),
        **base,
    )
    faded = evaluate_assistance_policy(
        unaided, AssistancePolicyConfig(fade_on_evidence=True)
    )
    fixed = evaluate_assistance_policy(
        unaided, AssistancePolicyConfig(fade_on_evidence=False)
    )
    assert faded.help_level is HelpLevel.WAIT
    assert fixed.help_level is HelpLevel.GUIDED_OBSERVATION
    assert faded.independence_claimed is False

    shown = AssistanceBasis(
        attempts=(
            _attempt(AttemptResult.CORRECT, AssistanceCondition.RECORDED_HELP_SHOWN),
        ),
        **base,
    )
    reduced = evaluate_assistance_policy(
        shown, AssistancePolicyConfig(fade_on_evidence=True)
    )
    assert reduced.help_level is HelpLevel.GUIDED_OBSERVATION
    assert "reduce_support_without_independence_claim" in reduced.reason_codes
    assert reduced.independence_claimed is False


def test_media_consistency_gate_falls_back_while_loose_config_ignores_payload() -> None:
    basis = AssistanceBasis(
        attempts=(_attempt(AttemptResult.WRONG), _attempt(AttemptResult.WRONG)),
        blockage_reviewed=True,
        blockage_cause=BlockageCause.UNDERSTANDING,
        renderable_media=frozenset({MediaForm.STATIC_SVG, MediaForm.TEXT}),
        plan_declared_media=MediaForm.STATIC_SVG,
    )
    preference = (
        MediaForm.INTERACTIVE_DEMO,
        MediaForm.STATIC_SVG,
        MediaForm.STEPS,
        MediaForm.TEXT,
    )
    strict = evaluate_assistance_policy(
        basis,
        AssistancePolicyConfig(
            medium_preference=preference, require_media_consistency=True
        ),
    )
    assert strict.media_form is MediaForm.STATIC_SVG
    assert strict.media_fallback is True
    assert "media_consistency_gate_applied" in strict.reason_codes
    loose = evaluate_assistance_policy(
        basis,
        AssistancePolicyConfig(
            medium_preference=preference, require_media_consistency=False
        ),
    )
    assert loose.media_form is MediaForm.INTERACTIVE_DEMO
    assert "media_consistency_gate_disabled" in loose.reason_codes


def test_policy_is_deterministic_and_rejects_invalid_inputs() -> None:
    basis = AssistanceBasis(
        attempts=(_attempt(AttemptResult.WRONG), _attempt(AttemptResult.WRONG)),
        blockage_reviewed=True,
        blockage_cause=BlockageCause.UNDERSTANDING,
        renderable_media=frozenset({MediaForm.STATIC_SVG, MediaForm.TEXT}),
        plan_declared_media=MediaForm.STATIC_SVG,
    )
    first = evaluate_assistance_policy(basis)
    second = evaluate_assistance_policy(basis)
    assert first == second
    assert first.reason_codes == tuple(sorted(first.reason_codes))
    with pytest.raises(ValueError):
        AssistanceBasis(renderable_media=frozenset())
    with pytest.raises(ValueError):
        AssistanceBasis(renderable_media=frozenset({MediaForm.NONE}))
    with pytest.raises(ValueError):
        AssistancePolicyConfig(medium_preference=())
    with pytest.raises(ValueError):
        AssistancePolicyConfig(
            medium_preference=(MediaForm.STATIC_SVG, MediaForm.STATIC_SVG)
        )
    with pytest.raises(TypeError):
        evaluate_assistance_policy({"intent": "default"})  # type: ignore[arg-type]


def test_assisted_contract_accepts_all_media_forms_and_requires_valid_base() -> None:
    cases = [
        (
            _svg_document(),
            MediaForm.STATIC_SVG,
            HelpLevel.KEY_KNOWLEDGE,
            {
                "kind": "prediction",
                "prompt": "先预测。",
                "requiredBeforeReveal": True,
            },
            "host_required",
        ),
        (
            _demo_document(),
            MediaForm.INTERACTIVE_DEMO,
            HelpLevel.PARTIAL_DEMONSTRATION,
            {
                "kind": "prediction",
                "prompt": "先预测。",
                "requiredBeforeReveal": True,
            },
            "host_required",
        ),
        (
            _steps_document(),
            MediaForm.STEPS,
            HelpLevel.KEY_KNOWLEDGE,
            {
                "kind": "self_explanation",
                "prompt": "先解释。",
                "requiredBeforeReveal": True,
            },
            "host_required",
        ),
        (_text_document(), MediaForm.TEXT, HelpLevel.KEY_KNOWLEDGE, None, "immediate"),
    ]
    for document, media, level, slot, enforcement in cases:
        validate_explainer_document(document)
        document = {
            **document,
            "assistance": _assistance(
                media=media,
                help_level=level,
                learner_output=slot,
                enforcement=enforcement,
                withhold=True,
            ),
        }
        contract = validate_assisted_explainer_document(document)
        assert contract.media_form is media
        assert contract.help_level is level


def test_contract_rejects_mismatch_unsafe_html_and_inconsistent_gate() -> None:
    svg = _svg_document()
    with pytest.raises(AssistanceContractError):
        validate_assisted_explainer_document(svg)
    wrong_media = {
        **svg,
        "assistance": _assistance(
            media=MediaForm.INTERACTIVE_DEMO,
            learner_output={
                "kind": "prediction",
                "prompt": "先预测。",
                "requiredBeforeReveal": True,
            },
            enforcement="host_required",
        ),
    }
    with pytest.raises(AssistanceContractError):
        validate_assisted_explainer_document(wrong_media)
    tampered = {
        **svg,
        "html": svg["html"].replace(
            "<script>", '<script src="https://evil.example">', 1
        ),
        "assistance": _assistance(media=MediaForm.STATIC_SVG),
    }
    with pytest.raises(ValueError):
        validate_assisted_explainer_document(tampered)
    slot = {"kind": "prediction", "prompt": "先预测。", "requiredBeforeReveal": True}
    for block in (
        _assistance(
            media=MediaForm.STATIC_SVG, learner_output=slot, enforcement="immediate"
        ),
        _assistance(
            media=MediaForm.STATIC_SVG,
            learner_output=slot,
            enforcement="host_required",
            withhold=False,
        ),
        _assistance(
            media=MediaForm.STATIC_SVG,
            help_level=HelpLevel.WAIT,
            learner_output=slot,
            enforcement="host_required",
        ),
        _assistance(media=MediaForm.STATIC_SVG, reasons=["z", "a"]),
        _assistance(media=MediaForm.STATIC_SVG, reasons=["a", "a"]),
        {**_assistance(media=MediaForm.STATIC_SVG), "extra": True},
    ):
        with pytest.raises(AssistanceContractError):
            parse_assistance_contract(block)


def test_learner_output_slot_and_submission_gate_reveal() -> None:
    slot = parse_learner_output_slot(
        {
            "kind": "prediction",
            "prompt": "执行后 a 的值？",
            "requiredBeforeReveal": True,
        }
    )
    assert isinstance(slot, LearnerOutputSlot)
    assert reveal_is_allowed(slot, None) is False
    with pytest.raises(AssistanceContractError):
        parse_learner_output_slot(
            {"kind": "prediction", "prompt": "", "requiredBeforeReveal": True}
        )
    with pytest.raises(AssistanceContractError):
        parse_learner_output_slot(
            {"kind": "other", "prompt": "x", "requiredBeforeReveal": True}
        )
    submission = parse_learner_output_submission(
        {"kind": "prediction", "text": "a 仍然是 [[1]]"}
    )
    assert isinstance(submission, LearnerOutputSubmission)
    assert reveal_is_allowed(slot, submission) is True
    assert validate_learner_output_against_slot(slot, submission) is submission
    wrong_kind = parse_learner_output_submission(
        {"kind": "self_explanation", "text": "因为..."}
    )
    with pytest.raises(AssistanceContractError):
        validate_learner_output_against_slot(slot, wrong_kind)
    with pytest.raises(AssistanceContractError):
        parse_learner_output_submission({"kind": "prediction", "text": ""})
    with pytest.raises(AssistanceContractError):
        parse_learner_output_submission({"kind": "prediction", "text": "x" * 2001})
    with pytest.raises(AssistanceContractError):
        parse_learner_output_submission({"kind": "prediction", "text": "bad\x00text"})
    optional = LearnerOutputSlot(
        kind=LearnerOutputKind.SELF_EXPLANATION,
        prompt="可选解释。",
        required_before_reveal=False,
    )
    assert reveal_is_allowed(optional, None) is True


def test_offline_experiment_runner_is_deterministic_and_zero_provider(
    tmp_path: Path,
) -> None:
    from evals.assistance_policy_offline import build_report

    root = Path(__file__).resolve().parents[2]
    report = build_report(
        db_path=tmp_path / "missing.sqlite3",
        traces_dir=None,
        pilot_dir=root / "experiments" / "learning-pilot",
        evals_root=root / "backend" / "evals",
    )
    assert report["schema"] == "assistance-policy-offline/v1"
    assert report["budget"]["providerCalls"] == 0
    assert report["budget"]["networkCalls"] == 0
    assert report["budget"]["tokens"] == 0
    assert report["evidenceLevels"]["L3"].startswith("NOT RUN")
    assert report["evidenceLevels"]["L4"].startswith("NOT RUN")
    assert report["rawMaterialAudit"]["pilot"]["authorized"] is False
    assert report["rawMaterialAudit"]["pilot"]["realLearningEffect"] == "NOT RUN"
    assert report["rawMaterialAudit"]["database"]["status"] == "MISSING"
    ids = [experiment["id"] for experiment in report["experiments"]]
    assert ids == [
        "E1_medium",
        "E2_prediction_before_reveal",
        "E3_evidence_fading",
        "E4_consistency_gate",
        "E5_combined",
    ]
    e2 = report["experiments"][1]
    assert e2["metrics"]["spoilerRisk"]["A"]["k"] == 0
    assert e2["metrics"]["spoilerRisk"]["pairedN"] >= 10
    assert e2["explicitRequestGateViolations"] == {
        "prediction_gate_required": 0,
        "immediate_reveal": 0,
    }
    e4 = report["experiments"][3]
    assert e4["metrics"]["contractValid"]["A"]["rate"] == 1.0
    assert e4["metrics"]["contractValid"]["B"]["rate"] < 1.0
    assert (
        report["experiments"][2]["metrics"]["assisted"]["A"]["rate"]
        < report["experiments"][2]["metrics"]["assisted"]["B"]["rate"]
    )
    serialized = json.dumps(report, ensure_ascii=False, sort_keys=True)
    assert "http://" not in serialized and "https://" not in serialized


def test_agent_guidance_decision_is_the_policy_decision_for_the_assembled_basis() -> None:
    from app.services.agent.teaching_turn_guidance import (
        assistance_basis_from_learning_context,
        build_teaching_turn_guidance,
    )

    context = {
        "learningState": {
            "observed": {
                "recentAttempts": {
                    "state": "records",
                    "items": [
                        {
                            "attemptId": "a1",
                            "result": "wrong",
                            "occurredAt": "2026-01-01T00:00:00+00:00",
                            "submissionKind": "answered",
                            "hintState": {"state": "unknown"},
                        }
                    ],
                }
            }
        }
    }
    media = frozenset({MediaForm.STEPS, MediaForm.TEXT})
    basis = assistance_basis_from_learning_context(
        context,
        blockage_reviewed=True,
        blockage_cause=BlockageCause.UNDERSTANDING,
        renderable_media=media,
    )
    expected = evaluate_assistance_policy(basis)
    guidance = build_teaching_turn_guidance(
        context,
        blockage_reviewed=True,
        blockage_cause=BlockageCause.UNDERSTANDING,
        renderable_media=media,
    )

    assert guidance.help_level is expected.help_level
    assert guidance.media_form is expected.media_form
    assert guidance.learner_output_kind is expected.learner_output_kind
    assert (
        guidance.require_output_before_reveal
        is expected.require_output_before_reveal
    )
    assert guidance.withhold_answer is expected.withhold_answer
    assert guidance.reason_codes == expected.reason_codes
    assert guidance.independence_claimed is False
