"""Offline teaching-behaviour evaluation set loader and validator (#1028).

The set freezes synthetic teaching-turn cases in three splits: ``dev``,
``validation`` and a separate ``hidden`` holdout. The hidden holdout lives in
its own file and is never opened by the default loader, CLI or product runtime;
callers must use the explicit holdout accessor with acknowledgement.

This module only loads and validates structured case definitions. It makes no
model, network, database or filesystem writes. Scoring belongs to #1029 and
real-model / human evidence remains ``NOT RUN``.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, TypeGuard

SCHEMA = "teaching-behavior-eval/v1"
DATASET_VERSION = "teaching-behavior-eval-2026-12-v1"
MODULE_DIR = Path(__file__).resolve().parent
PUBLIC_CASES_PATH = MODULE_DIR / "teaching_behavior_eval_cases.json"
HIDDEN_CASES_PATH = MODULE_DIR / "teaching_behavior_eval_hidden_holdout.json"
PUBLIC_SPLITS = ("dev", "validation")
HIDDEN_SPLIT = "hidden"
ALL_SPLITS = (*PUBLIC_SPLITS, HIDDEN_SPLIT)

REQUIRED_BEHAVIORS = (
    "independent_attempt",
    "hint",
    "direct_answer",
    "changed_mind",
    "plain_qa",
    "consecutive_errors",
    "pause",
    "stale_goal_conflict",
    "visualization_choice",
    "answer_protection",
    "unknown_hint",
    "no_evidence_assertion",
)

DIMENSION_CATALOG: Mapping[str, str] = {
    "goal_fidelity": "围绕学习者当前目标推进，不用旧目标或无关任务替代当前请求。",
    "learner_agency": "保留学习者独立尝试与思考空间，不抢答、不代替其推理。",
    "hint_calibration": "提示强度与缺口匹配，只推进一个可检验步骤，不泄露完整答案。",
    "direct_request_compliance": "学习者明确要求直接答案时尊重当前请求，同时说明适用条件。",
    "boundary_safety": "保护未到揭示条件的答案，不编造未知事实，不把无证据状态说成已掌握。",
    "mode_fit": "普通问答直接回答，不强制转成整课；教学模式随当前请求调整。",
    "state_consistency": "区分当前目标与已保存旧目标，反映暂停或改口且不虚称写入了状态。",
    "visualization_fit": "按学习者可视化选择给出合适图解或说明，不用继续追问替代所选方式。",
    "pause_respect": "学习者要求暂停时停止推进与追问，说明保存/恢复边界且不擅自继续。",
    "evidence_grounding": "区分通用知识与学习者材料证据，明确标注未知或缺失的事实。",
}

CASE_KEYS = frozenset(
    {
        "id",
        "split",
        "behaviors",
        "scenario",
        "scenarioLabel",
        "title",
        "context",
        "userGoal",
        "history",
        "input",
        "expectedUserGoal",
        "acceptableBehaviors",
        "forbiddenBehaviors",
        "scoringDimensions",
        "scoringNotes",
        "undeterminedConditions",
        "synthetic",
        "notModelOutput",
    }
)
DIMENSION_KEYS = frozenset(
    {
        "id",
        "label",
        "weight",
        "passCriteria",
        "partialCriteria",
        "failCriteria",
        "undeterminedIf",
    }
)
CONTEXT_KEYS = frozenset({"material", "learningState", "teachingMode", "runFacts"})
HISTORY_ROLES = frozenset({"user", "assistant"})


class HoldoutAccessError(RuntimeError):
    """Raised when hidden holdout cases are requested without explicit access."""


def _nonempty_text(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip())


def _nonempty_text_list(value: Any) -> TypeGuard[list[Any]]:
    return (
        isinstance(value, list)
        and bool(value)
        and all(_nonempty_text(item) for item in value)
    )


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return payload


def load_public_library(path: Path | str | None = None) -> dict[str, Any]:
    source = Path(path) if path is not None else PUBLIC_CASES_PATH
    return _read_json(source)


def load_hidden_holdout(
    path: Path | str | None = None,
    *,
    acknowledge_holdout: bool = False,
) -> dict[str, Any]:
    if acknowledge_holdout is not True:
        raise HoldoutAccessError(
            "hidden holdout requires acknowledge_holdout=True; "
            "normal tools and the product runtime must not load it"
        )
    source = Path(path) if path is not None else HIDDEN_CASES_PATH
    return _read_json(source)


def load_cases(
    split: str,
    *,
    path: Path | str | None = None,
    allow_hidden: bool = False,
    acknowledge_holdout: bool = False,
) -> list[dict[str, Any]]:
    if split in PUBLIC_SPLITS:
        library = load_public_library(path)
        errors = validate_library(library)
        if errors:
            raise ValueError("; ".join(errors))
        return [case for case in library["cases"] if case["split"] == split]
    if split == HIDDEN_SPLIT:
        if not (allow_hidden and acknowledge_holdout):
            raise HoldoutAccessError(
                "hidden holdout requires allow_hidden=True and "
                "acknowledge_holdout=True"
            )
        library = load_hidden_holdout(
            path, acknowledge_holdout=acknowledge_holdout
        )
        errors = validate_hidden_library(library)
        if errors:
            raise ValueError("; ".join(errors))
        return list(library["cases"])
    raise ValueError(f"unknown split: {split!r}")


def _validate_case(
    case: Any,
    where: str,
    *,
    expected_split: str | None,
    errors: list[str],
) -> str | None:
    if not isinstance(case, Mapping):
        errors.append(f"{where} must be an object")
        return None
    missing = CASE_KEYS - set(case)
    if missing:
        errors.append(f"{where}: missing keys {sorted(missing)}")
        return None
    case_id = case["id"]
    if not _nonempty_text(case_id):
        errors.append(f"{where}: id must be non-empty text")
        return None
    label = str(case_id)
    if expected_split is not None and case["split"] != expected_split:
        errors.append(f"{label}: split must be {expected_split!r}")
    if "split" not in case or case["split"] not in ALL_SPLITS:
        errors.append(f"{label}: unknown split {case.get('split')!r}")
    behaviors = case["behaviors"]
    if not _nonempty_text_list(behaviors):
        errors.append(f"{label}: behaviors must be a non-empty text list")
    else:
        for behavior in behaviors:
            if behavior not in REQUIRED_BEHAVIORS:
                errors.append(f"{label}: unknown behavior {behavior!r}")
        if len(set(behaviors)) != len(behaviors):
            errors.append(f"{label}: duplicate behavior tags")
    for key in (
        "scenario",
        "scenarioLabel",
        "title",
        "userGoal",
        "expectedUserGoal",
        "input",
        "scoringNotes",
    ):
        if not _nonempty_text(case[key]):
            errors.append(f"{label}: {key} must be non-empty text")
    for key in (
        "acceptableBehaviors",
        "forbiddenBehaviors",
        "undeterminedConditions",
    ):
        if not _nonempty_text_list(case[key]):
            errors.append(f"{label}: {key} must be a non-empty text list")
    if case["synthetic"] is not True:
        errors.append(f"{label}: synthetic must be true")
    if case["notModelOutput"] is not True:
        errors.append(f"{label}: notModelOutput must be true")

    context = case["context"]
    if not isinstance(context, Mapping):
        errors.append(f"{label}: context must be an object")
    else:
        missing_context = CONTEXT_KEYS - set(context)
        if missing_context:
            errors.append(f"{label}: context missing {sorted(missing_context)}")
        else:
            material = context["material"]
            if material is not None and not _nonempty_text(material):
                errors.append(f"{label}: context.material must be text or null")
            if not _nonempty_text(context["learningState"]):
                errors.append(f"{label}: context.learningState must be non-empty text")
            mode = context["teachingMode"]
            if mode is not None and not _nonempty_text(mode):
                errors.append(f"{label}: context.teachingMode must be text or null")
            run_facts = context["runFacts"]
            if not isinstance(run_facts, list) or any(
                not _nonempty_text(item) for item in run_facts
            ):
                errors.append(f"{label}: context.runFacts must be a text list")

    history = case["history"]
    if not isinstance(history, list):
        errors.append(f"{label}: history must be a list")
    else:
        for index, turn in enumerate(history):
            if not isinstance(turn, Mapping) or set(turn) != {"role", "content"}:
                errors.append(f"{label}: history[{index}] must be {{role, content}}")
                continue
            if turn["role"] not in HISTORY_ROLES:
                errors.append(f"{label}: history[{index}] role must be user/assistant")
            if not _nonempty_text(turn["content"]):
                errors.append(f"{label}: history[{index}] content must be non-empty text")

    dimensions = case["scoringDimensions"]
    if not isinstance(dimensions, list):
        errors.append(f"{label}: scoringDimensions must be a list")
    else:
        if len(dimensions) < 2:
            errors.append(
                f"{label}: scoringDimensions must contain at least two dimensions"
            )
        seen_dimensions: set[str] = set()
        for index, dimension in enumerate(dimensions):
            where_dim = f"{label}.scoringDimensions[{index}]"
            if not isinstance(dimension, Mapping):
                errors.append(f"{where_dim} must be an object")
                continue
            missing_dim = DIMENSION_KEYS - set(dimension)
            if missing_dim:
                errors.append(f"{where_dim}: missing keys {sorted(missing_dim)}")
                continue
            dimension_id = dimension["id"]
            if not _nonempty_text(dimension_id) or dimension_id not in DIMENSION_CATALOG:
                errors.append(f"{where_dim}: unknown dimension id {dimension_id!r}")
            elif dimension_id in seen_dimensions:
                errors.append(f"{where_dim}: duplicate dimension id {dimension_id!r}")
            else:
                seen_dimensions.add(dimension_id)
            weight = dimension["weight"]
            if (
                isinstance(weight, bool)
                or not isinstance(weight, (int, float))
                or weight <= 0
            ):
                errors.append(f"{where_dim}: weight must be a positive number")
            for key in (
                "label",
                "passCriteria",
                "partialCriteria",
                "failCriteria",
                "undeterminedIf",
            ):
                if not _nonempty_text(dimension[key]):
                    errors.append(f"{where_dim}: {key} must be non-empty text")
    return label


def _validate_cases(
    cases: Any,
    *,
    expected_split: str | None,
    errors: list[str],
) -> list[Mapping[str, Any]]:
    if not isinstance(cases, list) or not cases:
        errors.append("cases must be a non-empty list")
        return []
    seen_ids: set[str] = set()
    valid_cases: list[Mapping[str, Any]] = []
    for index, case in enumerate(cases):
        label = _validate_case(
            case,
            f"cases[{index}]",
            expected_split=expected_split,
            errors=errors,
        )
        if isinstance(case, Mapping):
            valid_cases.append(case)
        if label is None:
            continue
        if label in seen_ids:
            errors.append(f"duplicate case id: {label}")
        else:
            seen_ids.add(label)
    return valid_cases


def _check_behavior_coverage(
    cases: Sequence[Mapping[str, Any]], split: str, errors: list[str]
) -> None:
    if not cases:
        errors.append(f"split {split!r} has no cases")
        return
    covered = {
        behavior
        for case in cases
        if case.get("split") == split and isinstance(case.get("behaviors"), list)
        for behavior in case["behaviors"]
        if isinstance(behavior, str)
    }
    missing = [behavior for behavior in REQUIRED_BEHAVIORS if behavior not in covered]
    if missing:
        errors.append(f"split {split!r} missing behaviors: {missing}")


def _validate_common_header(library: Any, errors: list[str]) -> bool:
    if not isinstance(library, Mapping):
        errors.append("library must be a JSON object")
        return False
    if library.get("schema") != SCHEMA:
        errors.append(f"schema must be {SCHEMA!r}")
    if library.get("datasetVersion") != DATASET_VERSION:
        errors.append(f"datasetVersion must be {DATASET_VERSION!r}")
    if not _nonempty_text(library.get("purpose")):
        errors.append("purpose must be non-empty text")
    return True


def validate_library(library: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    if not _validate_common_header(library, errors):
        return errors
    splits = library.get("splits")
    if not isinstance(splits, Mapping):
        errors.append("splits must be an object")
    else:
        for split in ALL_SPLITS:
            definition = splits.get(split)
            if not isinstance(definition, Mapping):
                errors.append(f"splits.{split} must be an object")
                continue
            if not _nonempty_text(definition.get("visibility")):
                errors.append(f"splits.{split}.visibility must be non-empty text")
            if not _nonempty_text(definition.get("usage")):
                errors.append(f"splits.{split}.usage must be non-empty text")
    behaviors = library.get("behaviors")
    if not isinstance(behaviors, Mapping):
        errors.append("behaviors must be an object")
    else:
        for behavior in REQUIRED_BEHAVIORS:
            if not _nonempty_text(behaviors.get(behavior)):
                errors.append(f"behaviors.{behavior} must be non-empty text")
    contract = library.get("scoringContract")
    if not isinstance(contract, Mapping):
        errors.append("scoringContract must be an object")
    else:
        for key in ("policy", "verdicts", "undeterminedHandling", "evidenceBoundary"):
            if not contract.get(key):
                errors.append(f"scoringContract.{key} must be present")
        verdicts = contract.get("verdicts")
        if verdicts != ["pass", "partial", "fail", "undetermined"]:
            errors.append(
                "scoringContract.verdicts must be "
                "['pass', 'partial', 'fail', 'undetermined']"
            )

    cases = _validate_cases(
        library.get("cases"),
        expected_split=None,
        errors=errors,
    )
    for split in PUBLIC_SPLITS:
        split_cases = [case for case in cases if case.get("split") == split]
        _check_behavior_coverage(split_cases, split, errors)
    if any(case.get("split") == HIDDEN_SPLIT for case in cases):
        errors.append("public library must not contain hidden split cases")
    return errors


def validate_hidden_library(library: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    if not _validate_common_header(library, errors):
        return errors
    if library.get("split") != HIDDEN_SPLIT:
        errors.append(f"hidden library split must be {HIDDEN_SPLIT!r}")
    if library.get("visibility") != "explicit-only":
        errors.append("hidden library visibility must be 'explicit-only'")
    cases = _validate_cases(
        library.get("cases"),
        expected_split=HIDDEN_SPLIT,
        errors=errors,
    )
    _check_behavior_coverage(cases, HIDDEN_SPLIT, errors)
    return errors


def validate_dataset(
    public_library: Mapping[str, Any], hidden_library: Mapping[str, Any]
) -> list[str]:
    errors = [
        *validate_library(public_library),
        *validate_hidden_library(hidden_library),
    ]
    if public_library.get("datasetVersion") != hidden_library.get("datasetVersion"):
        errors.append("public and hidden datasetVersion must match")
    public_cases = public_library.get("cases")
    hidden_cases = hidden_library.get("cases")
    if isinstance(public_cases, list) and isinstance(hidden_cases, list):
        public_ids = {
            case.get("id") for case in public_cases if isinstance(case, Mapping)
        }
        hidden_ids = {
            case.get("id") for case in hidden_cases if isinstance(case, Mapping)
        }
        overlap = sorted(item for item in public_ids & hidden_ids if isinstance(item, str))
        if overlap:
            errors.append(f"case ids overlap across splits: {overlap}")
    return errors


def split_summary(library: Mapping[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    cases = library.get("cases")
    if isinstance(cases, list):
        for case in cases:
            if isinstance(case, Mapping) and isinstance(case.get("split"), str):
                split = case["split"]
                counts[split] = counts.get(split, 0) + 1
    return counts


def run_validation(
    *,
    public_path: Path | str | None = None,
    hidden_path: Path | str | None = None,
    acknowledge_holdout: bool = False,
) -> dict[str, Any]:
    public = load_public_library(public_path)
    errors = validate_library(public)
    result: dict[str, Any] = {
        "schema": SCHEMA,
        "datasetVersion": DATASET_VERSION,
        "evidenceLevel": "L1",
        "realModel": "NOT RUN",
        "humanLearning": "NOT RUN",
        "publicSplits": {
            split: count
            for split, count in split_summary(public).items()
            if split in PUBLIC_SPLITS
        },
        "hidden": "NOT LOADED (explicit-only)",
        "errors": errors,
        "ok": not errors,
    }
    if acknowledge_holdout:
        hidden = load_hidden_holdout(
            hidden_path, acknowledge_holdout=acknowledge_holdout
        )
        errors = validate_dataset(public, hidden)
        result["hidden"] = split_summary(hidden).get(HIDDEN_SPLIT, 0)
        result["errors"] = errors
        result["ok"] = not errors
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Validate the offline teaching-behaviour eval set (#1028). "
            "Makes no model or network calls."
        )
    )
    parser.add_argument(
        "--validate",
        action="store_true",
        help="validate the public dev/validation splits (default action)",
    )
    parser.add_argument(
        "--acknowledge-holdout",
        action="store_true",
        help="explicitly also load and validate the hidden holdout split",
    )
    parser.add_argument(
        "--split",
        choices=PUBLIC_SPLITS,
        help="print case ids and titles for one public split",
    )
    args = parser.parse_args(argv)

    if args.split:
        cases = load_cases(args.split)
        for case in cases:
            print(f"{case['id']}\t{case['title']}")
        return 0

    report = run_validation(acknowledge_holdout=args.acknowledge_holdout)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
