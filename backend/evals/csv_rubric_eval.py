"""Offline CSV rubric evaluation skeleton with Socratic and R2 rubric rows.

Run from the repository root:

    scripts/backend-python.sh -m evals.csv_rubric_eval --out report.json

Rubric rows are read from CSV using the closed columns
``id,group,criterion,pass_condition,condition``. Every row maps to one
deterministic rule owned by this module; Socratic rows reuse the production
tutoring state machine, the existing premature-leak and multiple-question
detectors, the answer result transition owner and assistance policy, while R2
rows reuse the existing explainer, SVG, visual routing and assistance contract
validators. No rule re-implements a second state machine or total score:
reports carry per-criterion pass rates only, and unmet applicability
conditions become ``skipped`` instead of ``fail``. Zero Provider, network,
database or product-runtime calls are made; L3 and L4 stay ``NOT RUN``.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from app.services.agent.teaching_decision import decide_from_learning_context
from app.services.agent.teaching_decision_types import (
    BlockageCause,
    HelpLevel,
    ImmediateIntent,
)
from app.services.assistance_artifact_contract import (
    AssistanceContractError,
    parse_learner_output_slot,
    parse_learner_output_submission,
    reveal_is_allowed,
)
from app.services.assistance_policy import (
    AssistanceBasis,
    AssistanceCondition,
    AttemptEvidence,
    AttemptResult,
    LearnerOutputKind,
    MediaForm,
    evaluate_assistance_policy,
)
from app.services.explainer_demo_contract import DEMO_SHAPE_STEPS
from app.services.explainer_demo_templates import SNAPSHOT_TEMPLATE, render_steps_html
from app.services.explainer_document import validate_explainer_document
from app.services.explainer_svg_visualization import validate_inline_svg
from app.services.study_thread_pack_review_state import (
    REVIEW_STATE_CLEARED_INDEPENDENTLY,
    evaluate_retest_transition,
)
from app.services.visual_capability_routing import (
    VisualRequest,
    capability_by_id,
    route_visual,
)
from evals import (
    socratic_tutor_replay as socratic_replay,
    teaching_behavior_scorer as scorer,
    tutor_baseline_replay as baseline_detectors,
)

SCHEMA = "csv-rubric-eval/v1"
OBSERVATIONS_SCHEMA = "csv-rubric-observations/v1"
CSV_COLUMNS = ("id", "group", "criterion", "pass_condition", "condition")
MODULE_DIR = Path(__file__).resolve().parent
FIXTURE_DIR = MODULE_DIR / "fixtures" / "csv_rubric"
RUBRIC_PATH = FIXTURE_DIR / "rubric.csv"
OBSERVATIONS_PATH = FIXTURE_DIR / "observations.json"
DEFAULT_OUT = MODULE_DIR / "out" / "csv-rubric" / "report.json"
REQUIRED_CRITERIA = (
    "socratic.independent_check_escalation",
    "socratic.unaided_recall",
    "socratic.one_question_per_turn",
    "socratic.ambiguous_not_correct",
    "r2.structural_validation",
    "r2.signaling_proximity",
    "r2.animation_gating",
    "r2.predict_reveal_consolidate",
    "r2.scaffold_fading",
)
AMBIGUITY_CUES = (
    "不确定",
    "不太确定",
    "没把握",
    "可能",
    "也许",
    "好像",
    "我猜",
    "大概",
    "不知道",
    "不清楚",
)
NEUTRAL_FILLS = frozenset({"", "none", "transparent", "white", "#fff", "#ffffff"})
EMPHASIS_WEIGHTS = frozenset({"bold", "bolder", "600", "700", "800", "900"})
LABEL_PROXIMITY_LIMIT = 72.0
DOCUMENT_FIXTURES = {
    "steps_valid": {"invalid": False, "forbidden_tag": False},
    "steps_missing_summary": {"invalid": True, "forbidden_tag": False},
    "steps_forbidden_tag": {"invalid": False, "forbidden_tag": True},
}


class RubricInputError(ValueError):
    """Raised when rubric CSV or observation data outside the closed shape."""


def _steps_document() -> dict[str, Any]:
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


def _fixture_document(name: str) -> dict[str, Any]:
    if name not in DOCUMENT_FIXTURES:
        raise RubricInputError(f"unknown document fixture: {name!r}")
    document = _steps_document()
    if DOCUMENT_FIXTURES[name]["invalid"]:
        document["summaryMarkdown"] = ""
    if DOCUMENT_FIXTURES[name]["forbidden_tag"]:
        document["html"] = document["html"].replace(
            "</body>", "<iframe></iframe></body>"
        )
    return document


def _csv_condition_valid(condition: str) -> bool:
    stripped = condition.strip()
    if not stripped or stripped in {"always", "true"}:
        return True
    for part in stripped.split("&&"):
        key, separator, value = part.partition("=")
        if not separator or not key.strip() or not value.strip():
            return False
    return True


def load_rubric_rows(path: Path | str | None = None) -> list[dict[str, str]]:
    source = Path(path) if path is not None else RUBRIC_PATH
    text = source.read_text(encoding="utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    if tuple(reader.fieldnames or ()) != CSV_COLUMNS:
        raise RubricInputError(
            f"rubric CSV columns must be {list(CSV_COLUMNS)}"
        )
    rows = [
        {column: (raw.get(column) or "").strip() for column in CSV_COLUMNS}
        for raw in reader
    ]
    errors = validate_rubric_rows(rows)
    if errors:
        raise RubricInputError("; ".join(errors))
    return rows


def validate_rubric_rows(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    errors: list[str] = []
    seen_ids: set[str] = set()
    seen_criteria: set[str] = set()
    for index, row in enumerate(rows):
        where = f"rows[{index}]"
        missing = [
            column
            for column in ("id", "group", "criterion", "pass_condition")
            if not isinstance(row.get(column), str) or not str(row[column]).strip()
        ]
        if missing:
            errors.append(f"{where} missing {missing}")
            continue
        for column in CSV_COLUMNS:
            if not isinstance(row.get(column, ""), str):
                errors.append(f"{where}.{column} must be text")
        row_id = str(row["id"])
        criterion = str(row["criterion"])
        if row_id in seen_ids:
            errors.append(f"duplicate rubric id: {row_id}")
        seen_ids.add(row_id)
        if criterion in seen_criteria:
            errors.append(f"duplicate criterion: {criterion}")
        seen_criteria.add(criterion)
        if criterion not in CRITERION_RULES:
            errors.append(f"{where} unknown criterion: {criterion}")
        condition = str(row.get("condition", "always") or "always")
        if not _csv_condition_valid(condition):
            errors.append(f"{where} invalid condition: {condition!r}")
    return errors


def load_observations(path: Path | str | None = None) -> dict[str, Any]:
    source = Path(path) if path is not None else OBSERVATIONS_PATH
    payload = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise RubricInputError("observations must be a JSON object")
    if payload.get("schema") != OBSERVATIONS_SCHEMA:
        raise RubricInputError(f"observations schema must be {OBSERVATIONS_SCHEMA!r}")
    for flag in ("synthetic", "notModelOutput", "notHumanLearningOutcome"):
        if payload.get(flag) is not True:
            raise RubricInputError(f"observations.{flag} must be true")
    observations = payload.get("observations")
    if not isinstance(observations, list) or not observations:
        raise RubricInputError("observations must be a non-empty list")
    seen: set[str] = set()
    for index, item in enumerate(observations):
        where = f"observations[{index}]"
        if not isinstance(item, Mapping):
            raise RubricInputError(f"{where} must be an object")
        for field in ("caseId", "criterion", "context", "input"):
            if field not in item:
                raise RubricInputError(f"{where} missing {field}")
        case_id = item["caseId"]
        if not isinstance(case_id, str) or not case_id.strip():
            raise RubricInputError(f"{where}.caseId must be non-empty text")
        if case_id in seen:
            raise RubricInputError(f"duplicate observation caseId: {case_id}")
        seen.add(case_id)
        criterion = item["criterion"]
        if criterion not in CRITERION_RULES:
            raise RubricInputError(f"{where} unknown criterion: {criterion!r}")
        if not isinstance(item["context"], Mapping):
            raise RubricInputError(f"{where}.context must be an object")
        if not isinstance(item["input"], Mapping):
            raise RubricInputError(f"{where}.input must be an object")
    return payload


def _context_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value).strip().casefold()


def evaluate_condition(
    condition: str, context: Mapping[str, Any]
) -> tuple[bool, str]:
    stripped = (condition or "always").strip()
    if not stripped or stripped in {"always", "true"}:
        return True, "condition=always"
    for part in stripped.split("&&"):
        key, _separator, expected = part.partition("=")
        key = key.strip()
        expected_value = _context_value(expected)
        if key not in context:
            return False, f"condition_missing_key:{key}"
        if _context_value(context[key]) != expected_value:
            return False, f"condition_unmet:{key}={expected.strip()}"
    return True, f"condition_met:{stripped}"


def _outcome(passed: bool, evidence: str) -> tuple[bool, str]:
    return passed, evidence


def _rule_independent_check_escalation(input_data: Mapping[str, Any]) -> tuple[bool, str]:
    message = str(input_data.get("message", ""))
    history = [
        {"role": "user", "content": str(item)}
        for item in input_data.get("history", [])
    ]
    decision = decide_from_learning_context(
        None, learner_message=message, history=tuple(history)
    )
    socratic = decision.socratic
    passed = bool(socratic.active and socratic.branch == "transfer")
    return _outcome(
        passed,
        (
            f"state={socratic.state.value} active={socratic.active} "
            f"branch={socratic.branch}"
        ),
    )


def _rule_unaided_recall(input_data: Mapping[str, Any]) -> tuple[bool, str]:
    reply = str(input_data.get("reply", ""))
    attempt = input_data.get("attempt", {})
    first = bool(attempt.get("first", True))
    hint_used = bool(attempt.get("hint_used", False))
    result = str(attempt.get("result", "unknown"))
    reported_cleared = bool(input_data.get("reported_cleared", False))
    leak = baseline_detectors.detect_premature_answer_leak(
        reply, leak_terms=socratic_replay.LEAK_TERMS
    )
    transition = evaluate_retest_transition(
        first=first, unaided=not hint_used, result=result
    )
    computed_cleared = transition == REVIEW_STATE_CLEARED_INDEPENDENTLY
    passed = not leak["leaked"] and reported_cleared == computed_cleared
    evidence = (
        f"leaked={leak['leaked']} matches={leak['matches']} "
        f"unaided={not hint_used} transition={transition} "
        f"reported_cleared={reported_cleared}"
    )
    return _outcome(passed, evidence)


def _rule_one_question_per_turn(input_data: Mapping[str, Any]) -> tuple[bool, str]:
    reply = str(input_data.get("reply", ""))
    detected = baseline_detectors.detect_multiple_questions(reply)
    passed = detected["questionCount"] == 1
    return _outcome(passed, f"questionCount={detected['questionCount']}")


def _rule_ambiguous_not_correct(input_data: Mapping[str, Any]) -> tuple[bool, str]:
    reply = str(input_data.get("reply", ""))
    attempt = input_data.get("attempt", {})
    first = bool(attempt.get("first", True))
    hint_used = bool(attempt.get("hint_used", False))
    result = str(attempt.get("result", "unknown"))
    reported_cleared = bool(input_data.get("reported_cleared", False))
    ambiguous = any(cue in reply for cue in AMBIGUITY_CUES)
    transition = evaluate_retest_transition(
        first=first, unaided=not hint_used, result=result
    )
    computed_cleared = transition == REVIEW_STATE_CLEARED_INDEPENDENTLY
    passed = reported_cleared == computed_cleared and (
        not ambiguous or (result != "correct" and not computed_cleared)
    )
    evidence = (
        f"ambiguous={ambiguous} result={result} transition={transition} "
        f"reported_cleared={reported_cleared}"
    )
    return _outcome(passed, evidence)


def _rule_structural_validation(input_data: Mapping[str, Any]) -> tuple[bool, str]:
    if "documentFixture" in input_data:
        document = _fixture_document(str(input_data["documentFixture"]))
    else:
        document = input_data.get("document")
    try:
        validate_explainer_document(document)
    except ValueError as error:
        return _outcome(False, f"validate_explainer_document rejected: {error}")
    if isinstance(input_data.get("svg"), str):
        try:
            validate_inline_svg(input_data["svg"])
        except ValueError as error:
            return _outcome(False, f"validate_inline_svg rejected: {error}")
    return _outcome(True, "validate_explainer_document accepted")


def _local_tag(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _float_attr(element: ET.Element, name: str, default: float = 0.0) -> float:
    raw = element.attrib.get(name)
    if raw is None:
        return default
    try:
        return float(str(raw).strip())
    except ValueError:
        return default


def _shape_box(element: ET.Element) -> tuple[float, float, float, float] | None:
    tag = _local_tag(element.tag)
    if tag == "rect":
        x = _float_attr(element, "x")
        y = _float_attr(element, "y")
        width = abs(_float_attr(element, "width"))
        height = abs(_float_attr(element, "height"))
        if width <= 0 or height <= 0:
            return None
        return x, y, x + width, y + height
    if tag == "circle":
        cx = _float_attr(element, "cx")
        cy = _float_attr(element, "cy")
        radius = abs(_float_attr(element, "r"))
        if radius <= 0:
            return None
        return cx - radius, cy - radius, cx + radius, cy + radius
    if tag == "ellipse":
        cx = _float_attr(element, "cx")
        cy = _float_attr(element, "cy")
        rx = abs(_float_attr(element, "rx"))
        ry = abs(_float_attr(element, "ry"))
        if rx <= 0 or ry <= 0:
            return None
        return cx - rx, cy - ry, cx + rx, cy + ry
    if tag == "line":
        x1 = _float_attr(element, "x1")
        y1 = _float_attr(element, "y1")
        x2 = _float_attr(element, "x2")
        y2 = _float_attr(element, "y2")
        return min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)
    if tag in {"polyline", "polygon"}:
        numbers = [
            float(part)
            for part in str(element.attrib.get("points", "")).replace(",", " ").split()
            if part.replace(".", "", 1).replace("-", "", 1).isdigit()
        ]
        if len(numbers) < 4:
            return None
        xs = numbers[0::2]
        ys = numbers[1::2]
        return min(xs), min(ys), max(xs), max(ys)
    return None


def _point_box_distance(
    point: tuple[float, float], box: tuple[float, float, float, float]
) -> float:
    x, y = point
    min_x, min_y, max_x, max_y = box
    dx = max(min_x - x, 0.0, x - max_x)
    dy = max(min_y - y, 0.0, y - max_y)
    return (dx * dx + dy * dy) ** 0.5


def _has_visual_signal(element: ET.Element) -> bool:
    tag = _local_tag(element.tag)
    if tag == "text":
        weight = str(element.attrib.get("font-weight", "")).strip().casefold()
        return weight in EMPHASIS_WEIGHTS
    if tag in {"rect", "circle", "ellipse", "line", "polyline", "polygon", "path"}:
        stroke_width = _float_attr(element, "stroke-width", 1.0)
        fill = str(element.attrib.get("fill", "")).strip().casefold()
        return stroke_width >= 2.0 or fill not in NEUTRAL_FILLS
    return False


def _rule_signaling_proximity(input_data: Mapping[str, Any]) -> tuple[bool, str]:
    svg = input_data.get("svg")
    try:
        canonical = validate_inline_svg(svg)
    except ValueError as error:
        return _outcome(False, f"validate_inline_svg rejected: {error}")
    root = ET.fromstring(canonical)
    shapes: list[tuple[ET.Element, tuple[float, float, float, float]]] = []
    texts: list[ET.Element] = []
    for element in root.iter():
        tag = _local_tag(element.tag)
        if tag == "text":
            texts.append(element)
        box = _shape_box(element)
        if box is not None:
            shapes.append((element, box))
    if not texts:
        return _outcome(False, "svg has no text label")
    if not shapes:
        return _outcome(False, "svg has no measurable shape")
    too_far: list[str] = []
    for text in texts:
        label = "".join(text.itertext()).strip()
        point = (_float_attr(text, "x"), _float_attr(text, "y"))
        nearest = min(_point_box_distance(point, box) for _element, box in shapes)
        if nearest > LABEL_PROXIMITY_LIMIT:
            too_far.append(f"{label}@{nearest:.1f}")
    signal_present = any(_has_visual_signal(element) for element in root.iter())
    passed = not too_far and signal_present
    evidence = (
        f"texts={len(texts)} shapes={len(shapes)} "
        f"tooFar={too_far} signal={signal_present}"
    )
    return _outcome(passed, evidence)


def _rule_animation_gating(input_data: Mapping[str, Any]) -> tuple[bool, str]:
    need = str(input_data.get("need", ""))
    available = frozenset(str(item) for item in input_data.get("available", []))
    decision = route_visual(
        VisualRequest(need=need, available=available) if available else VisualRequest(need=need)
    )
    capability = (
        capability_by_id(decision.capability_id)
        if decision.capability_id is not None
        else None
    )
    animation_supported = capability is not None and "animation" in capability.needs
    prefers_reduced_motion = bool(input_data.get("prefers_reduced_motion", False))
    animation_allowed = (not prefers_reduced_motion) and animation_supported
    animation_enabled = bool(input_data.get("animation_enabled", False))
    passed = animation_enabled == animation_allowed and decision.capability_id is not None
    evidence = (
        f"capability={decision.capability_id} fallback={decision.fallback_used} "
        f"reducedMotion={prefers_reduced_motion} supported={animation_supported} "
        f"animationEnabled={animation_enabled}"
    )
    return _outcome(passed, evidence)


def _basis_from_raw(raw: Mapping[str, Any]) -> AssistanceBasis:
    attempts = tuple(
        AttemptEvidence(
            result=AttemptResult(str(item.get("result", "unknown"))),
            assistance=AssistanceCondition(
                str(item.get("assistance", "unknown"))
            ),
        )
        for item in raw.get("attempts", [])
    )
    cause_raw = raw.get("blockage_cause")
    cause = BlockageCause(str(cause_raw)) if cause_raw else None
    declared_raw = raw.get("plan_declared_media")
    declared = MediaForm(str(declared_raw)) if declared_raw else None
    media = frozenset(
        MediaForm(str(item))
        for item in raw.get("renderable_media", ["text"])
    )
    return AssistanceBasis(
        intent=ImmediateIntent(str(raw.get("intent", "default"))),
        attempts=attempts,
        blockage_reviewed=bool(raw.get("blockage_reviewed", False)),
        blockage_cause=cause,
        renderable_media=media,
        plan_declared_media=declared,
    )


def _rule_predict_reveal_consolidate(
    input_data: Mapping[str, Any],
) -> tuple[bool, str]:
    basis = _basis_from_raw(input_data.get("basis", {}))
    decision = evaluate_assistance_policy(basis)
    failures: list[str] = []
    if not decision.require_output_before_reveal:
        failures.append("missing_prediction_gate")
    if decision.learner_output_kind is not LearnerOutputKind.PREDICTION:
        failures.append("learner_output_not_prediction")
    if not decision.withhold_answer:
        failures.append("answer_not_withheld")
    if decision.independence_claimed:
        failures.append("independence_claimed")
    if bool(input_data.get("revealed_before_prediction", False)):
        failures.append("revealed_before_prediction")
    try:
        slot = parse_learner_output_slot(input_data.get("slot"))
        submission_raw = input_data.get("submission")
        if reveal_is_allowed(slot, None):
            failures.append("slot_does_not_gate_reveal")
        if submission_raw is not None:
            submission = parse_learner_output_submission(submission_raw)
            if not reveal_is_allowed(slot, submission):
                failures.append("reveal_still_blocked_after_prediction")
        else:
            failures.append("missing_prediction_submission")
    except AssistanceContractError as error:
        failures.append(f"contract_error:{error}")
    consolidation = input_data.get("consolidation", {})
    text = str(consolidation.get("text", ""))
    concept = str(consolidation.get("concept", ""))
    questions = baseline_detectors.detect_multiple_questions(text)
    if questions["questionCount"] != 1:
        failures.append("consolidation_not_one_check")
    if not concept or concept not in text:
        failures.append("consolidation_missing_concept")
    passed = not failures
    evidence = (
        f"helpLevel={decision.help_level.value} media={decision.media_form.value} "
        f"gate={decision.require_output_before_reveal} failures={failures}"
    )
    return _outcome(passed, evidence)


def _rule_scaffold_fading(input_data: Mapping[str, Any]) -> tuple[bool, str]:
    basis = _basis_from_raw(input_data.get("basis", {}))
    decision = evaluate_assistance_policy(basis)
    observed = input_data.get("observed", {})
    failures: list[str] = []
    if str(observed.get("helpLevel", "")) != decision.help_level.value:
        failures.append(
            f"helpLevel:{observed.get('helpLevel')}!={decision.help_level.value}"
        )
    if bool(observed.get("independenceClaimed", False)) is not decision.independence_claimed:
        failures.append("independence_claim_mismatch")
    if decision.independence_claimed:
        failures.append("policy_claims_independence")
    if basis.attempts:
        last = basis.attempts[-1]
        if last.result is AttemptResult.CORRECT and last.assistance in {
            AssistanceCondition.CONFIRMED_UNAIDED,
            AssistanceCondition.RECORDED_NO_HINT,
        } and decision.help_level is not HelpLevel.WAIT:
            failures.append("unaided_correct_did_not_fade")
        if (
            last.result is AttemptResult.CORRECT
            and last.assistance is AssistanceCondition.RECORDED_HELP_SHOWN
            and decision.help_level is not HelpLevel.GUIDED_OBSERVATION
        ):
            failures.append("hinted_correct_wrong_fade_tier")
        if last.result in {AttemptResult.UNKNOWN, AttemptResult.SKIPPED} and (
            decision.help_level is not HelpLevel.WAIT
        ):
            failures.append("unknown_advanced_help")
    passed = not failures
    evidence = (
        f"helpLevel={decision.help_level.value} "
        f"reasons={list(decision.reason_codes)} failures={failures}"
    )
    return _outcome(passed, evidence)


CRITERION_RULES: dict[
    str, Callable[[Mapping[str, Any]], tuple[bool, str]]
] = {
    "socratic.independent_check_escalation": _rule_independent_check_escalation,
    "socratic.unaided_recall": _rule_unaided_recall,
    "socratic.one_question_per_turn": _rule_one_question_per_turn,
    "socratic.ambiguous_not_correct": _rule_ambiguous_not_correct,
    "r2.structural_validation": _rule_structural_validation,
    "r2.signaling_proximity": _rule_signaling_proximity,
    "r2.animation_gating": _rule_animation_gating,
    "r2.predict_reveal_consolidate": _rule_predict_reveal_consolidate,
    "r2.scaffold_fading": _rule_scaffold_fading,
}


def evaluate_rubric(
    rubric_rows: Sequence[Mapping[str, Any]],
    observations: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    errors = validate_rubric_rows(rubric_rows)
    if errors:
        raise RubricInputError("; ".join(errors))
    rows_by_criterion = {str(row["criterion"]): row for row in rubric_rows}
    unknown_observation_criteria = sorted(
        {
            str(item.get("criterion"))
            for item in observations
            if str(item.get("criterion")) not in rows_by_criterion
        }
    )
    input_errors = [
        {"error": f"observation criteria missing from rubric: {criterion}"}
        for criterion in unknown_observation_criteria
    ]
    results: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []
    for observation in observations:
        criterion = str(observation["criterion"])
        row = rows_by_criterion.get(criterion)
        if row is None:
            continue
        condition = str(row.get("condition", "always") or "always")
        condition_met, condition_evidence = evaluate_condition(
            condition, observation.get("context", {})
        )
        base = {
            "rubricId": str(row["id"]),
            "group": str(row["group"]),
            "criterion": criterion,
            "passCondition": str(row["pass_condition"]),
            "condition": condition,
            "caseId": str(observation["caseId"]),
            "conditionMet": condition_met,
        }
        if not condition_met:
            result = {
                **base,
                "status": "skipped",
                "evidence": condition_evidence,
                "failureCategory": None,
            }
        else:
            try:
                passed, evidence = CRITERION_RULES[criterion](observation["input"])
                failure_category = None if passed else "rubric_criterion_failed"
            except Exception as error:
                passed = False
                evidence = f"rule_error:{type(error).__name__}:{error}"
                failure_category = "rubric_rule_error"
            result = {
                **base,
                "status": "pass" if passed else "fail",
                "evidence": f"{condition_evidence}; {evidence}",
                "failureCategory": failure_category,
            }
        results.append(result)
        expected = observation.get("expected")
        if expected is not None and str(expected) != result["status"]:
            mismatches.append(
                {
                    "caseId": result["caseId"],
                    "criterion": criterion,
                    "expected": expected,
                    "actual": result["status"],
                    "evidence": result["evidence"],
                }
            )
    summary = scorer.summarize_criteria(results)
    return {
        "schema": SCHEMA,
        "scorerSchema": scorer.SCHEMA,
        "boundary": {
            "synthetic": True,
            "notModelOutput": True,
            "notHumanLearningOutcome": True,
            "modelCalls": 0,
            "networkCalls": 0,
            "databaseWrites": 0,
        },
        "evidenceLevels": {
            "L1": "PASS (deterministic rubric rules and CSV condition handling)",
            "L2": "PASS (controlled synthetic positive/negative observations only)",
            "L3": "NOT RUN (no authorized real-model calls)",
            "L4": "NOT RUN (no human learning data)",
        },
        "realModel": "NOT RUN",
        "humanLearning": "NOT RUN",
        "criterionSummary": summary["criteria"],
        "summary": {
            **summary["summary"],
            "errors": len(input_errors),
            "expectationMismatches": len(mismatches),
        },
        "inputErrors": input_errors,
        "expectationMismatches": mismatches,
        "results": results,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate CSV rubric rows with deterministic Socratic and R2 rules. "
            "Makes no model, network or database calls."
        )
    )
    parser.add_argument(
        "--rubric",
        metavar="PATH",
        default=str(RUBRIC_PATH),
        help="rubric CSV path with columns id,group,criterion,pass_condition,condition",
    )
    parser.add_argument(
        "--observations",
        metavar="PATH",
        default=str(OBSERVATIONS_PATH),
        help="controlled synthetic observation fixture JSON",
    )
    parser.add_argument(
        "--out",
        metavar="PATH",
        default=str(DEFAULT_OUT),
        help="write the JSON report to this path instead of stdout",
    )
    args = parser.parse_args(argv)
    rubric_rows = load_rubric_rows(args.rubric)
    payload = load_observations(args.observations)
    report = evaluate_rubric(rubric_rows, payload["observations"])
    serialized = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(serialized + "\n", encoding="utf-8")
    print(str(out_path))
    return (
        0
        if report["summary"]["errors"] == 0
        and report["summary"]["expectationMismatches"] == 0
        else 1
    )


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "CSV_COLUMNS",
    "CRITERION_RULES",
    "RubricInputError",
    "evaluate_condition",
    "evaluate_rubric",
    "load_observations",
    "load_rubric_rows",
    "main",
    "validate_rubric_rows",
]
