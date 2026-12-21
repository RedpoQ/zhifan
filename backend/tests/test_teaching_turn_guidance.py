"""Offline tests for turning projected learning context into turn guidance."""

from __future__ import annotations

import json

import pytest

from app.services.agent.teaching_decision_types import (
    BlockageCause,
    HelpLevel,
    ImmediateIntent,
)
from app.services.agent.teaching_turn_guidance import (
    DEFAULT_RENDERABLE_MEDIA,
    GUIDANCE_SCHEMA,
    TeachingTurnGuidance,
    assistance_basis_from_learning_context,
    assistance_basis_references,
    build_teaching_turn_guidance,
    build_visual_request,
)
from app.services.assistance_policy import (
    AssistanceBasis,
    AssistanceCondition,
    AttemptResult,
    LearnerOutputKind,
    MediaForm,
    evaluate_assistance_policy,
)
from app.services.visual_capability_routing import (
    REGISTRY_VERSION,
    VisualCapabilityError,
    VisualRequest,
    capability_by_id,
    route_visual,
)


def _attempt_item(
    *,
    attempt_id: str,
    result: str,
    occurred_at: str,
    hint_state: str | None = None,
    submission_kind: str = "answered",
) -> dict[str, object]:
    item: dict[str, object] = {
        "attemptId": attempt_id,
        "result": result,
        "occurredAt": occurred_at,
        "submissionKind": submission_kind,
    }
    if hint_state is not None:
        item["hintState"] = {
            "state": hint_state,
            "source": "test",
            "scope": {"attemptId": attempt_id},
            "limitations": [],
        }
    return item


def _context(
    *,
    attempts: list[dict[str, object]] | None = None,
    attempts_state: str = "records",
    observations: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    recent_attempts: dict[str, object] = {
        "state": attempts_state,
        "items": list(attempts or []),
        "count": len(attempts or []),
    }
    return {
        "learningState": {
            "observed": {
                "recentAttempts": recent_attempts,
                "weaknesses": {
                    "count": 1,
                    "items": [{"summary": "把结论当理由", "sourceRef": "weakness_items:1"}],
                },
            }
        },
        "recentObservations": {
            "state": "not_provided",
            "reason": "requires_study_thread_objective_or_revision",
        }
        if observations is None
        else {
            "state": "records" if observations else "no_records",
            "items": observations,
        },
    }


def test_empty_context_keeps_independent_attempt_and_reserves_visual_route() -> None:
    guidance = build_teaching_turn_guidance(None)

    assert isinstance(guidance, TeachingTurnGuidance)
    assert guidance.schema == GUIDANCE_SCHEMA
    assert guidance.help_level is HelpLevel.WAIT
    assert guidance.media_form is MediaForm.NONE
    assert guidance.learner_output_kind is None
    assert guidance.require_output_before_reveal is False
    assert guidance.withhold_answer is True
    assert guidance.independence_claimed is False
    assert "no_attempt_evidence" in guidance.reason_codes
    assert "preserve_independent_attempt" in guidance.reason_codes
    wire = guidance.to_wire()
    assert wire["visualRoute"] is None
    assert set(wire) == {
        "schema",
        "policyVersion",
        "helpLevel",
        "mediaForm",
        "learnerOutputKind",
        "requireOutputBeforeReveal",
        "withholdAnswer",
        "mediaFallback",
        "independenceClaimed",
        "reasonCodes",
        "visualRoute",
    }
    json.dumps(wire, ensure_ascii=False)


def test_learning_context_attempts_are_ordered_and_hint_state_stays_three_way() -> None:
    context = _context(
        attempts=[
            _attempt_item(
                attempt_id="a2",
                result="wrong",
                occurred_at="2026-01-02T00:00:00+00:00",
                hint_state="shown",
            ),
            _attempt_item(
                attempt_id="a1",
                result="correct",
                occurred_at="2026-01-01T00:00:00+00:00",
                hint_state="not_recorded",
            ),
        ]
    )

    basis = assistance_basis_from_learning_context(
        context,
        renderable_media=DEFAULT_RENDERABLE_MEDIA,
    )

    assert [item.result for item in basis.attempts] == [
        AttemptResult.CORRECT,
        AttemptResult.WRONG,
    ]
    assert [item.assistance for item in basis.attempts] == [
        AssistanceCondition.RECORDED_NO_HINT,
        AssistanceCondition.RECORDED_HELP_SHOWN,
    ]


def test_correct_attempt_fading_distinguishes_shown_from_not_recorded() -> None:
    faded = build_teaching_turn_guidance(
        _context(
            attempts=[
                _attempt_item(
                    attempt_id="a1",
                    result="correct",
                    occurred_at="2026-01-01T00:00:00+00:00",
                    hint_state="not_recorded",
                )
            ]
        )
    )
    reduced = build_teaching_turn_guidance(
        _context(
            attempts=[
                _attempt_item(
                    attempt_id="a1",
                    result="correct",
                    occurred_at="2026-01-01T00:00:00+00:00",
                    hint_state="shown",
                )
            ]
        )
    )
    unknown = build_teaching_turn_guidance(
        _context(
            attempts=[
                _attempt_item(
                    attempt_id="a1",
                    result="correct",
                    occurred_at="2026-01-01T00:00:00+00:00",
                )
            ]
        )
    )

    assert faded.help_level is HelpLevel.WAIT
    assert faded.media_form is MediaForm.NONE
    assert reduced.help_level is HelpLevel.GUIDED_OBSERVATION
    assert reduced.media_form is MediaForm.TEXT
    assert unknown.help_level is HelpLevel.GUIDED_OBSERVATION
    assert unknown.media_form is MediaForm.TEXT
    assert all(
        guidance.independence_claimed is False
        for guidance in (faded, reduced, unknown)
    )


def test_reviewed_blockage_and_steps_media_require_learner_output() -> None:
    context = _context(
        attempts=[
            _attempt_item(
                attempt_id="a1",
                result="wrong",
                occurred_at="2026-01-01T00:00:00+00:00",
                hint_state="unknown",
            )
        ]
    )
    media = frozenset({MediaForm.STEPS, MediaForm.TEXT})

    gated = build_teaching_turn_guidance(
        context,
        blockage_reviewed=True,
        blockage_cause=BlockageCause.UNDERSTANDING,
        renderable_media=media,
    )

    assert gated.help_level is HelpLevel.KEY_KNOWLEDGE
    assert gated.media_form is MediaForm.STEPS
    assert gated.learner_output_kind is LearnerOutputKind.SELF_EXPLANATION
    assert gated.require_output_before_reveal is True
    assert gated.withhold_answer is True
    assert "learner_output_required_before_reveal" in gated.reason_codes
    assert "blockage_cause_key_knowledge" in gated.reason_codes

    unreviewed = build_teaching_turn_guidance(
        context,
        blockage_reviewed=False,
        blockage_cause=BlockageCause.UNDERSTANDING,
        renderable_media=media,
    )

    assert unreviewed.help_level is HelpLevel.WAIT
    assert unreviewed.media_form is MediaForm.NONE
    assert unreviewed.require_output_before_reveal is False
    assert "single_or_unreviewed_wrong_insufficient" in unreviewed.reason_codes


def test_explicit_intent_is_honored_without_forcing_learner_output() -> None:
    context = _context(
        attempts=[
            _attempt_item(
                attempt_id="a1",
                result="wrong",
                occurred_at="2026-01-01T00:00:00+00:00",
                hint_state="shown",
            )
        ]
    )
    media = frozenset({MediaForm.STEPS, MediaForm.TEXT})

    direct = build_teaching_turn_guidance(
        context,
        intent=ImmediateIntent.DIRECT_ANSWER,
        renderable_media=media,
    )
    paused = build_teaching_turn_guidance(
        context,
        intent=ImmediateIntent.PAUSE_OR_STOP,
        renderable_media=media,
    )

    assert direct.help_level is HelpLevel.FULL_DEMONSTRATION
    assert direct.media_form is MediaForm.STEPS
    assert direct.learner_output_kind is None
    assert direct.require_output_before_reveal is False
    assert direct.withhold_answer is False
    assert "explicit_direct_answer" in direct.reason_codes
    assert paused.help_level is HelpLevel.WAIT
    assert paused.media_form is MediaForm.NONE
    assert paused.withhold_answer is True


def test_recent_observations_supply_attempts_only_when_projection_has_none() -> None:
    context = _context(
        attempts=[],
        attempts_state="no_records",
        observations=[
            {
                "id": "obs-2",
                "occurredAt": "2026-01-02T00:00:00+00:00",
                "hintUsed": True,
                "details": {"result": "wrong", "judged": True},
            },
            {
                "id": "obs-1",
                "occurredAt": "2026-01-01T00:00:00+00:00",
                "hintUsed": False,
                "details": {"result": "correct", "judged": True},
            },
            {
                "id": "obs-reading",
                "occurredAt": "2026-01-03T00:00:00+00:00",
                "hintUsed": None,
                "details": {"unitId": "unit-1"},
            },
        ],
    )

    basis = assistance_basis_from_learning_context(
        context, blockage_reviewed=True
    )

    assert [item.result for item in basis.attempts] == [
        AttemptResult.CORRECT,
        AttemptResult.WRONG,
    ]
    assert [item.assistance for item in basis.attempts] == [
        AssistanceCondition.RECORDED_NO_HINT,
        AssistanceCondition.RECORDED_HELP_SHOWN,
    ]


def test_guidance_calls_the_existing_policy_owner_with_the_assembled_basis(
    monkeypatch,
) -> None:
    from app.services.agent import teaching_turn_guidance as guidance_module

    calls: list[AssistanceBasis] = []
    original = evaluate_assistance_policy

    def spy(basis: AssistanceBasis, config=None):
        calls.append(basis)
        return original(basis)

    monkeypatch.setattr(guidance_module, "evaluate_assistance_policy", spy)
    context = _context(
        attempts=[
            _attempt_item(
                attempt_id="a1",
                result="wrong",
                occurred_at="2026-01-01T00:00:00+00:00",
                hint_state="shown",
            )
        ]
    )
    media = frozenset({MediaForm.STATIC_SVG, MediaForm.TEXT})

    guidance = build_teaching_turn_guidance(
        context,
        blockage_reviewed=True,
        blockage_cause=BlockageCause.UNDERSTANDING,
        renderable_media=media,
        plan_declared_media=MediaForm.STATIC_SVG,
    )

    assert len(calls) == 1
    basis = calls[0]
    assert basis.attempts[0].assistance is AssistanceCondition.RECORDED_HELP_SHOWN
    assert basis.renderable_media == media
    assert basis.plan_declared_media is MediaForm.STATIC_SVG
    expected = original(basis)
    assert guidance.help_level is expected.help_level
    assert guidance.media_form is expected.media_form
    assert guidance.learner_output_kind is expected.learner_output_kind
    assert (
        guidance.require_output_before_reveal
        is expected.require_output_before_reveal
    )
    assert guidance.withhold_answer is expected.withhold_answer
    assert guidance.reason_codes == expected.reason_codes
    assert guidance.media_form is MediaForm.STATIC_SVG
    assert guidance.learner_output_kind is LearnerOutputKind.PREDICTION
    assert guidance.require_output_before_reveal is True
    assert guidance.visual_route is not None
    assert guidance.visual_route["registryVersion"] == REGISTRY_VERSION
    assert guidance.visual_route["capabilityId"] == "explainer.static_svg"
    assert guidance.visual_route["renderer"] == (
        "app.services.explainer_svg_visualization.render_svg_visualization_html"
    )
    assert guidance.visual_route["fallbackUsed"] is False
    assert guidance.visual_route["fallbackChain"] == []
    assert guidance.visual_route["learnerOutputKind"] == "prediction"
    assert guidance.to_wire()["visualRoute"] == guidance.visual_route


def test_media_forms_and_learner_output_kinds_map_to_visual_requests() -> None:
    text = build_visual_request(MediaForm.TEXT)
    steps = build_visual_request(
        MediaForm.STEPS, LearnerOutputKind.SELF_EXPLANATION
    )
    svg = build_visual_request(MediaForm.STATIC_SVG, LearnerOutputKind.PREDICTION)
    demo = build_visual_request(
        MediaForm.INTERACTIVE_DEMO, LearnerOutputKind.PREDICTION
    )

    assert text == VisualRequest(
        need="rich_text", preferred=("text.markdown",)
    )
    assert steps == VisualRequest(
        need="stepwise_explanation",
        preferred=("explainer.steps",),
        learner_output_kind="self_explanation",
    )
    assert svg == VisualRequest(
        need="static_schematic",
        preferred=("explainer.static_svg",),
        learner_output_kind="prediction",
    )
    assert demo == VisualRequest(
        need="process_sequence",
        preferred=("explainer.mechanism",),
        requires_interaction=True,
        learner_output_kind="prediction",
    )
    assert build_visual_request(MediaForm.NONE) is None
    assert build_visual_request(
        MediaForm.NONE, LearnerOutputKind.PREDICTION
    ) is None
    assert route_visual(steps).capability_id == "explainer.steps"
    assert route_visual(svg).capability_id == "explainer.static_svg"
    assert route_visual(demo).capability_id == "explainer.mechanism"
    with pytest.raises(TypeError):
        build_visual_request("static_svg")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        build_visual_request(MediaForm.STATIC_SVG, "prediction")  # type: ignore[arg-type]
    with pytest.raises(VisualCapabilityError):
        VisualRequest(need="rich_text", learner_output_kind="Bad Kind")


def test_turn_guidance_outputs_renderer_and_fallback_for_steps() -> None:
    context = _context(
        attempts=[
            _attempt_item(
                attempt_id="a1",
                result="wrong",
                occurred_at="2026-01-01T00:00:00+00:00",
                hint_state="unknown",
            )
        ]
    )
    media = frozenset({MediaForm.STEPS, MediaForm.TEXT})

    guidance = build_teaching_turn_guidance(
        context,
        blockage_reviewed=True,
        blockage_cause=BlockageCause.UNDERSTANDING,
        renderable_media=media,
    )

    assert guidance.media_form is MediaForm.STEPS
    assert guidance.learner_output_kind is LearnerOutputKind.SELF_EXPLANATION
    assert guidance.visual_route is not None
    assert guidance.visual_route["capabilityId"] == "explainer.steps"
    assert guidance.visual_route["renderer"] == (
        "app.services.explainer_demo_templates.render_steps_html"
    )
    assert guidance.visual_route["fallbackUsed"] is False
    assert guidance.visual_route["fallbackChain"] == []
    assert capability_by_id("explainer.steps").fallback_ids == (
        "openui.steps",
        "text.markdown",
    )
    assert guidance.visual_route["unmetRequirements"] == []
    assert guidance.visual_route["learnerOutputKind"] == "self_explanation"


def test_turn_guidance_reports_explicit_fallback_when_capability_is_unavailable() -> (
    None
):
    context = _context(
        attempts=[
            _attempt_item(
                attempt_id="a1",
                result="wrong",
                occurred_at="2026-01-01T00:00:00+00:00",
                hint_state="unknown",
            )
        ]
    )
    media = frozenset({MediaForm.STATIC_SVG, MediaForm.TEXT})

    def limited_router(request: VisualRequest):
        return route_visual(
            VisualRequest(
                need=request.need,
                available=frozenset({"explainer.steps", "text.markdown"}),
                preferred=request.preferred,
                requires_interaction=request.requires_interaction,
                learner_output_kind=request.learner_output_kind,
            )
        )

    guidance = build_teaching_turn_guidance(
        context,
        blockage_reviewed=True,
        blockage_cause=BlockageCause.UNDERSTANDING,
        renderable_media=media,
        visual_router=limited_router,
    )

    assert guidance.media_form is MediaForm.STATIC_SVG
    assert guidance.visual_route is not None
    assert guidance.visual_route["capabilityId"] == "explainer.steps"
    assert guidance.visual_route["fallbackUsed"] is True
    assert guidance.visual_route["fallbackChain"] == [
        "explainer.static_svg",
        "openui.markdown",
        "explainer.steps",
        "text.markdown",
    ]
    assert guidance.visual_route["unmetRequirements"] == [
        "capability_unavailable"
    ]
    assert "fallback_applied" in guidance.visual_route["reasonCodes"]


def test_guidance_calls_the_existing_visual_router_with_the_mapped_request(
    monkeypatch,
) -> None:
    from app.services.agent import teaching_turn_guidance as guidance_module

    calls: list[VisualRequest] = []
    original = guidance_module.route_visual

    def spy(request: VisualRequest):
        calls.append(request)
        return original(request)

    monkeypatch.setattr(guidance_module, "route_visual", spy)
    context = _context(
        attempts=[
            _attempt_item(
                attempt_id="a1",
                result="wrong",
                occurred_at="2026-01-01T00:00:00+00:00",
                hint_state="unknown",
            )
        ]
    )

    guidance = build_teaching_turn_guidance(
        context,
        blockage_reviewed=True,
        blockage_cause=BlockageCause.UNDERSTANDING,
        renderable_media=frozenset({MediaForm.INTERACTIVE_DEMO, MediaForm.TEXT}),
    )

    assert len(calls) == 1
    assert calls[0] == VisualRequest(
        need="process_sequence",
        preferred=("explainer.mechanism",),
        requires_interaction=True,
        learner_output_kind="prediction",
    )
    assert guidance.visual_route is not None
    assert guidance.visual_route["capabilityId"] == "explainer.mechanism"
    assert guidance.visual_route["fallbackUsed"] is False


def test_guidance_records_basis_attempt_ids_and_prior_observation_activity() -> None:
    context = _context(
        attempts=[
            _attempt_item(
                attempt_id="a2",
                result="wrong",
                occurred_at="2026-01-02T00:00:00+00:00",
                hint_state="shown",
            ),
            _attempt_item(
                attempt_id="a1",
                result="correct",
                occurred_at="2026-01-01T00:00:00+00:00",
                hint_state="not_recorded",
            ),
        ],
        observations=[
            {
                "id": "obs-old",
                "activityId": "activity-old",
                "occurredAt": "2025-12-31T00:00:00+00:00",
                "hintUsed": False,
                "details": {"result": "correct", "judged": True},
            },
            {
                "id": "obs-new",
                "activityId": "activity-new",
                "occurredAt": "2026-01-03T00:00:00+00:00",
                "hintUsed": True,
                "details": {"result": "wrong", "judged": True},
            },
        ],
    )

    guidance = build_teaching_turn_guidance(context)

    references = guidance.basis_references
    assert references is not None
    assert references.attempt_ids == ("a1", "a2")
    assert references.observation_ids == ()
    assert references.prior_activity_id == "activity-new"
    assert references.source == "learningState.observed.recentAttempts"
    assert references.to_wire() == {
        "source": "learningState.observed.recentAttempts",
        "basisAttemptIds": ["a1", "a2"],
        "basisObservationIds": [],
        "priorActivityId": "activity-new",
    }


def test_guidance_basis_references_fall_back_to_observation_ids() -> None:
    context = _context(
        attempts=[],
        attempts_state="no_records",
        observations=[
            {
                "id": "obs-2",
                "activityId": "activity-2",
                "occurredAt": "2026-01-02T00:00:00+00:00",
                "hintUsed": True,
                "details": {"result": "wrong", "judged": True},
            },
            {
                "id": "obs-1",
                "activityId": "activity-1",
                "occurredAt": "2026-01-01T00:00:00+00:00",
                "hintUsed": False,
                "details": {"result": "correct", "judged": True},
            },
            {
                "id": "obs-reading",
                "activityId": "activity-reading",
                "occurredAt": "2026-01-03T00:00:00+00:00",
                "hintUsed": None,
                "details": {"unitId": "unit-1"},
            },
        ],
    )

    guidance = build_teaching_turn_guidance(context, blockage_reviewed=True)
    references = assistance_basis_references(context, blockage_reviewed=True)

    assert guidance.basis_references == references
    assert references.attempt_ids == ()
    assert references.observation_ids == ("obs-1", "obs-2")
    assert references.prior_activity_id == "activity-reading"
    assert references.source == "recentObservations"


def test_guidance_basis_references_are_empty_without_learning_context() -> None:
    guidance = build_teaching_turn_guidance(None)

    references = guidance.basis_references
    assert references is not None
    assert references.attempt_ids == ()
    assert references.observation_ids == ()
    assert references.prior_activity_id is None
    assert references.source == "none"


def test_guidance_basis_references_follow_the_attempt_window() -> None:
    attempts = [
        _attempt_item(
            attempt_id=f"a{index:02d}",
            result="wrong",
            occurred_at=f"2026-01-01T00:{index:02d}:00+00:00",
            hint_state="shown",
        )
        for index in range(1, 18)
    ]

    guidance = build_teaching_turn_guidance(_context(attempts=attempts))

    references = guidance.basis_references
    assert references is not None
    assert references.attempt_ids == tuple(f"a{index:02d}" for index in range(2, 18))
    assert references.observation_ids == ()
