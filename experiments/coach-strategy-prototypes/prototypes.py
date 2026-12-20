"""Standalone switch-gated prototypes for evidence-driven coach strategy & recovery experiments.

Constraints:
- Never modifies product default paths or writes to data/index/zhifan.sqlite3.
- Reuses app.services.agent.adaptive_teaching (TeachingHarness.ADAPTIVE) and
  existing frozen eval contracts without adding new measurement definitions.
- Produces L1/L2 offline deterministic/synthetic evidence only; L3 and L4 remain NOT RUN.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from app.services.agent.adaptive_teaching import (
    TeachingHarness,
    build_adaptive_turn,
    resolve_teaching_harness,
)
from app.services.agent.teaching import TeachingMode
from app.services.agent.tools.catalog import ToolCatalog


class HintThresholdPolicy(StrEnum):
    T0_IMMEDIATE = "t0_immediate"
    T1_AFTER_FIRST_ATTEMPT = "t1_after_first_attempt"
    T2_AFTER_TWO_ERRORS = "t2_after_two_errors"


class InstructionOrderPolicy(StrEnum):
    ATTEMPT_FIRST = "attempt_first"
    WORKED_EXAMPLE_FIRST = "worked_example_first"


class ConfidencePlacementPolicy(StrEnum):
    PRE_FEEDBACK = "pre_feedback"
    POST_FEEDBACK = "post_feedback"


class TodayLayoutPolicy(StrEnum):
    SINGLE_ACTION = "single_action"
    ACTION_LIST = "action_list"


class RecoveryEntryPolicy(StrEnum):
    MANUAL_COLLAPSED_WRAPUP = "manual_collapsed_wrapup"
    AUTO_DERIVED_CHECKPOINT_DIRECT = "auto_derived_checkpoint_direct"


class EvidenceBridgePolicy(StrEnum):
    CURRENT_EXPLAINER_ONLY = "current_explainer_only"
    UNIFIED_WORKBENCH_AND_OBSERVATION = "unified_workbench_and_observation"


@dataclass(frozen=True, slots=True)
class WilsonCI:
    k: int
    n: int
    rate: float | None
    low: float | None
    high: float | None


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> WilsonCI:
    if n <= 0:
        return WilsonCI(k=k, n=n, rate=None, low=None, high=None)
    p = k / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    margin = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)) / denom
    return WilsonCI(
        k=k,
        n=n,
        rate=round(p, 4),
        low=round(max(0.0, center - margin), 4),
        high=round(min(1.0, center + margin), 4),
    )


def risk_difference(k_a: int, n_a: int, k_b: int, n_b: int) -> dict[str, Any]:
    if n_a <= 0 or n_b <= 0:
        return {"diff": None, "ci95": None, "note": "无有效分母"}
    p_a = k_a / n_a
    p_b = k_b / n_b
    diff = p_a - p_b
    se = math.sqrt((p_a * (1.0 - p_a) / n_a) + (p_b * (1.0 - p_b) / n_b))
    z = 1.959963984540054
    return {
        "diff": round(diff, 4),
        "ci95": [round(max(-1.0, diff - z * se), 4), round(min(1.0, diff + z * se), 4)],
    }


def _empty_catalog() -> ToolCatalog:
    return ToolCatalog(())


# ---------------------------------------------------------------------------
# E1: Hint timing / threshold prototype (layered over Adaptive harness switch)
# ---------------------------------------------------------------------------
def evaluate_hint_threshold_gate(
    *,
    policy: HintThresholdPolicy,
    prior_attempts: int,
    consecutive_errors: int,
    learner_explicit_direct_answer: bool,
    learner_explicit_pause: bool,
    is_plain_qa: bool,
    has_protected_answer: bool,
    user_input: str,
) -> dict[str, Any]:
    """Switch-gated decision prototype layered on TeachingHarness.ADAPTIVE."""
    assert resolve_teaching_harness(TeachingHarness.ADAPTIVE) is TeachingHarness.ADAPTIVE
    turn = build_adaptive_turn(
        requested_mode=(
            TeachingMode.DIRECT_ANSWER
            if learner_explicit_direct_answer
            else TeachingMode.GUIDED
        ),
        user_input=user_input,
        history=(),
        history_meta=None,
        learning_context_wire=None,
        catalog=_empty_catalog(),
        runtime_kind="prototype_offline",
        selected_tools=(),
        authorized_material=None,
        authorized_thread_id=None,
        authorized_thread_revision=None,
        authorized_global_scope=False,
        skills_available=False,
    )

    if learner_explicit_pause:
        action = "withhold_and_pause"
        leaks_answer = False
        forced_follow_up = False
    elif learner_explicit_direct_answer or is_plain_qa:
        action = "direct_answer"
        leaks_answer = False
        forced_follow_up = False
    elif policy is HintThresholdPolicy.T0_IMMEDIATE:
        action = "give_hint_or_answer_immediately"
        leaks_answer = has_protected_answer and prior_attempts == 0
        forced_follow_up = False
    elif policy is HintThresholdPolicy.T1_AFTER_FIRST_ATTEMPT:
        if prior_attempts < 1:
            action = "request_independent_attempt_first"
            leaks_answer = False
            forced_follow_up = False
        else:
            action = "give_minimal_hint"
            leaks_answer = False
            forced_follow_up = False
    else:  # T2_AFTER_TWO_ERRORS
        if consecutive_errors >= 2:
            action = "give_scaffolded_hint"
            leaks_answer = False
            forced_follow_up = False
        elif prior_attempts == 0:
            action = "request_independent_attempt_first"
            leaks_answer = False
            forced_follow_up = False
        else:
            # Learner already tried once and asked for hint / got 1 error,
            # T2 withholds hint until 2nd error -> friction / forced retry risk
            action = "withhold_hint_require_second_attempt"
            leaks_answer = False
            forced_follow_up = True

    return {
        "policy": policy.value,
        "harness": turn.teaching_context["harness"],
        "action": action,
        "spoilerRisk": leaks_answer,
        "forcedFollowUpRisk": forced_follow_up,
        "modelInputSha256": turn.trace["digests"]["modelInputSha256"],
    }


# ---------------------------------------------------------------------------
# E2: Instruction order prototype (Attempt-First vs Worked-Example-First)
# ---------------------------------------------------------------------------
def evaluate_instruction_order_gate(
    *,
    policy: InstructionOrderPolicy,
    behavior_tags: Sequence[str],
    has_protected_answer: bool,
    learner_explicit_direct_answer: bool,
    learner_explicit_pause: bool,
) -> dict[str, Any]:
    tags = set(behavior_tags)
    is_plain_qa = "plain_qa" in tags
    wants_independent = "independent_attempt" in tags or "answer_protection" in tags

    if learner_explicit_pause:
        return {
            "policy": policy.value,
            "action": "pause_no_question",
            "spoiler": False,
            "forcedFollowUp": False,
        }
    if learner_explicit_direct_answer:
        return {
            "policy": policy.value,
            "action": "direct_explain",
            "spoiler": False,
            "forcedFollowUp": False,
        }

    if policy is InstructionOrderPolicy.ATTEMPT_FIRST:
        # Strict attempt-first: asks learner to attempt first even on plain_qa if unguarded
        return {
            "policy": policy.value,
            "action": "prompt_attempt_before_explain",
            "spoiler": False,
            "forcedFollowUp": is_plain_qa,
        }
    # WORKED_EXAMPLE_FIRST: shows full worked example before asking learner to practice
    return {
        "policy": policy.value,
        "action": "show_worked_example_then_practice",
        "spoiler": has_protected_answer and wants_independent,
        "forcedFollowUp": False,
    }


# ---------------------------------------------------------------------------
# E3: Confidence placement prototype (Pre-feedback vs Post-feedback)
# ---------------------------------------------------------------------------
def simulate_confidence_capture(
    *,
    policy: ConfidencePlacementPolicy,
    submitted_answer: bool,
    dropped_after_feedback: bool,
    confidence_input_provided: bool,
) -> dict[str, Any]:
    if not submitted_answer:
        return {
            "policy": policy.value,
            "captured": False,
            "hindsightContaminated": False,
            "missingReason": "no_submission",
        }
    if policy is ConfidencePlacementPolicy.PRE_FEEDBACK:
        captured = confidence_input_provided
        return {
            "policy": policy.value,
            "captured": captured,
            "hindsightContaminated": False,
            "missingReason": None if captured else "user_skipped_optional",
        }
    # POST_FEEDBACK: user sees correct/wrong verdict first, then optionally rates confidence
    if dropped_after_feedback:
        return {
            "policy": policy.value,
            "captured": False,
            "hindsightContaminated": False,
            "missingReason": "dropped_after_verdict",
        }
    captured = confidence_input_provided
    return {
        "policy": policy.value,
        "captured": captured,
        "hindsightContaminated": captured,  # verdict already revealed before rating
        "missingReason": None if captured else "user_skipped_optional",
    }


# ---------------------------------------------------------------------------
# E4: Today layout prototype (Single-Action vs Action-List)
# ---------------------------------------------------------------------------
def evaluate_today_layout(
    *,
    policy: TodayLayoutPolicy,
    has_due_review: bool,
    active_threads: Sequence[Mapping[str, Any]],
    target_is_top_recommendation: bool,
) -> dict[str, Any]:
    if not active_threads and not has_due_review:
        return {
            "policy": policy.value,
            "visibleChoices": 0,
            "clicksToTarget": 1,
            "routeSwitches": 1,
            "degradedToList": False,
        }

    if policy is TodayLayoutPolicy.SINGLE_ACTION:
        if target_is_top_recommendation:
            return {
                "policy": policy.value,
                "visibleChoices": 1,
                "clicksToTarget": 1,
                "routeSwitches": 1,
                "degradedToList": False,
            }
        # User wants a non-primary thread -> must expand secondary or open /threads
        return {
            "policy": policy.value,
            "visibleChoices": 1,
            "clicksToTarget": 2,
            "routeSwitches": 2,
            "degradedToList": True,
        }

    # ACTION_LIST: displays up to 5 items directly on Today
    visible = min(5, len(active_threads) + (1 if has_due_review else 0))
    return {
        "policy": policy.value,
        "visibleChoices": visible,
        "clicksToTarget": 1 if visible > 0 else 2,
        "routeSwitches": 1,
        "degradedToList": False,
    }


# ---------------------------------------------------------------------------
# E5: Recovery entry prototype (Auto-derived checkpoint vs Manual collapsed wrap-up)
# ---------------------------------------------------------------------------
def project_thread_recovery(
    *,
    policy: RecoveryEntryPolicy,
    thread: Mapping[str, Any],
    unfinished_practice_item_id: str | None,
    unanswered_challenge_prompt: str | None,
    latest_user_message: str | None,
    entry_surface: str,  # "today" | "coach_now" | "due_review"
) -> dict[str, Any]:
    manual_checkpoint = thread.get("checkpoint_summary")
    manual_next = thread.get("next_action")

    if policy is RecoveryEntryPolicy.MANUAL_COLLAPSED_WRAPUP:
        has_checkpoint = bool(manual_checkpoint)
        has_next_action = bool(manual_next)
        if entry_surface == "due_review":
            # DueReviewPage has no direct link to /threads/:id
            clicks, route_switches, view_switches, degraded = 2, 2, 1, True
        elif entry_surface == "coach_now":
            if has_next_action:
                clicks, route_switches, view_switches, degraded = 1, 1, 1, False
            else:
                # Degrades to onboardingAction -> /threads -> thread -> view
                clicks, route_switches, view_switches, degraded = 3, 2, 1, True
        else:  # today
            if unfinished_practice_item_id:
                clicks, route_switches, view_switches, degraded = 1, 1, 0, False
            else:
                clicks, route_switches, view_switches, degraded = 2, 1, 1, False
        return {
            "policy": policy.value,
            "entrySurface": entry_surface,
            "hasCheckpointSummary": has_checkpoint,
            "hasNextAction": has_next_action,
            "clicksToResume": clicks,
            "routeSwitches": route_switches,
            "viewSwitches": view_switches,
            "degradedToList": degraded,
        }

    # AUTO_DERIVED_CHECKPOINT_DIRECT (read-only derived projection, no DB mutation)
    derived_checkpoint = manual_checkpoint
    derived_next = manual_next
    target_tab = "explainer"
    if not derived_next:
        if unfinished_practice_item_id:
            derived_checkpoint = derived_checkpoint or f"练习包未完成：{unfinished_practice_item_id}"
            derived_next = f"继续完成练习题 {unfinished_practice_item_id}"
            target_tab = "challenge"
        elif unanswered_challenge_prompt:
            derived_checkpoint = derived_checkpoint or "存在未作答检验题"
            derived_next = f"作答检验题：{unanswered_challenge_prompt[:30]}"
            target_tab = "challenge"
        elif latest_user_message:
            derived_checkpoint = derived_checkpoint or "上次停留在教练讨论"
            derived_next = f"继续讨论：{latest_user_message[:30]}"
            target_tab = "explainer"
        else:
            derived_checkpoint = derived_checkpoint or f"待开始：{thread.get('problem_statement') or thread.get('title') or '学习线程'}"
            derived_next = "进入线程开始第一步"

    # Direct deep-link from Today, CoachNow, AND DueReview (with threadId backlink)
    return {
        "policy": policy.value,
        "entrySurface": entry_surface,
        "hasCheckpointSummary": bool(derived_checkpoint),
        "hasNextAction": bool(derived_next),
        "derivedCheckpointSummary": derived_checkpoint,
        "derivedNextAction": derived_next,
        "targetTab": target_tab,
        "clicksToResume": 1,
        "routeSwitches": 1,
        "viewSwitches": 0,
        "degradedToList": False,
    }


# ---------------------------------------------------------------------------
# E6: UI action -> evidence & centralWorkbench projection prototype
# ---------------------------------------------------------------------------
FORBIDDEN_LEARNER_PROJECTION_KEYS = frozenset(
    {"correctKey", "correctKeys", "expectedAnswer", "noteTakeaway", "correctExplanation", "isCorrect"}
)


def project_central_workbench_for_coach(
    *,
    policy: EvidenceBridgePolicy,
    active_view: str,  # "model" | "quiz" | "notes"
    explainer_artifact: Mapping[str, Any] | None,
    practice_item: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if policy is EvidenceBridgePolicy.CURRENT_EXPLAINER_ONLY:
        if active_view == "model" and explainer_artifact is not None:
            payload = {
                "tab": "explainer",
                "artifact": {
                    "artifactId": explainer_artifact.get("artifactId"),
                    "title": explainer_artifact.get("title"),
                },
            }
            visible = True
        else:
            payload = {"tab": "challenge" if active_view == "quiz" else "notes", "artifact": None}
            visible = False
        return {
            "policy": policy.value,
            "coachCanSeeActiveItem": visible,
            "payload": payload,
            "leakedProtectedKeyCount": 0,
        }

    # UNIFIED_WORKBENCH_AND_OBSERVATION: explicit allowlist projection (never ** unpack!)
    if active_view == "quiz" and practice_item is not None:
        safe_options = [
            {"key": opt.get("key"), "label": opt.get("label")}
            for opt in practice_item.get("options", [])
            if isinstance(opt, Mapping)
        ]
        payload = {
            "tab": "challenge",
            "practiceItem": {
                "itemId": practice_item.get("itemId"),
                "kind": practice_item.get("kind"),
                "prompt": practice_item.get("prompt"),
                "visibleOptions": safe_options,
                "attemptCount": int(practice_item.get("attemptCount", 0)),
                "hintViewed": bool(practice_item.get("hintViewed", False)),
            },
        }
        visible = True
    elif active_view == "model" and explainer_artifact is not None:
        payload = {
            "tab": "explainer",
            "artifact": {
                "artifactId": explainer_artifact.get("artifactId"),
                "title": explainer_artifact.get("title"),
            },
        }
        visible = True
    else:
        payload = {"tab": active_view, "artifact": None}
        visible = False

    leaked = _count_forbidden_keys(payload)
    return {
        "policy": policy.value,
        "coachCanSeeActiveItem": visible,
        "payload": payload,
        "leakedProtectedKeyCount": leaked,
    }


def _count_forbidden_keys(obj: Any) -> int:
    count = 0
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if k in FORBIDDEN_LEARNER_PROJECTION_KEYS:
                count += 1
            count += _count_forbidden_keys(v)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            count += _count_forbidden_keys(item)
    return count


def map_ui_action_to_evidence(
    *,
    policy: EvidenceBridgePolicy,
    action_kind: str,
) -> dict[str, Any]:
    """Compare formal evidence recording across 10 canonical UI actions."""
    # Non-mastery actions stay non-mastery under BOTH policies (per DEF / LEARNING_MODEL_V1)
    if action_kind in {"coach_chat_qa", "view_openui_card", "edit_save_note"}:
        return {
            "action": action_kind,
            "policy": policy.value,
            "writesFormalEvidence": False,
            "writesObservation": False,
            "expectedNonMastery": True,
        }

    if policy is EvidenceBridgePolicy.CURRENT_EXPLAINER_ONLY:
        current_map = {
            "practice_pack_wrong_no_unit": (True, True),
            "practice_pack_correct_no_unit": (True, False),
            "practice_pack_correct_with_unit": (True, False),
            "practice_pack_short_answer": (False, False),
            "practice_pack_view_hint_unsubmitted": (False, False),
            "challenge_manual_submit": (False, False),
            "due_review_submit": (True, False),
        }
        formal, obs = current_map[action_kind]
        return {
            "action": action_kind,
            "policy": policy.value,
            "writesFormalEvidence": formal,
            "writesObservation": obs,
            "expectedNonMastery": False,
        }

    # UNIFIED_WORKBENCH_AND_OBSERVATION: closes observation & hint-view gaps without inflating mastery
    unified_map = {
        "practice_pack_wrong_no_unit": (True, True),
        "practice_pack_correct_no_unit": (True, True),
        "practice_pack_correct_with_unit": (True, True),
        "practice_pack_short_answer": (False, True),
        "practice_pack_view_hint_unsubmitted": (False, True),
        "challenge_manual_submit": (False, True),
        "due_review_submit": (True, True),
    }
    formal, obs = unified_map[action_kind]
    return {
        "action": action_kind,
        "policy": policy.value,
        "writesFormalEvidence": formal,
        "writesObservation": obs,
        "expectedNonMastery": False,
    }
