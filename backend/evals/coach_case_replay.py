"""Offline replay for the #991 30-case coach key-step review library.

Run from the repository root:

    scripts/backend-python.sh -m evals.coach_case_replay
    scripts/backend-python.sh -m evals.coach_case_replay --case deep-01
    scripts/backend-python.sh -m evals.coach_case_replay --transcript injected.json

The replay reads the visible coach replies in the case library (or the
overrides in a transcript file) and checks the words the learner actually said
and the reply the coach actually showed. It never calls a model, network,
service process or user database. Rules, replay, real-model and human evidence
stay in separate fields; real-model and human evidence are NOT RUN.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, TypeGuard

SCHEMA = "coach-case-review/v1"
CASES_PATH = Path(__file__).with_name("coach_case_review_cases.json")
REQUIRED_CATEGORIES: Mapping[str, int] = {
    "深度理解": 5,
    "项目实践": 5,
    "前置补齐": 4,
    "误解纠正": 4,
    "受挫与反馈": 3,
    "知识关联": 3,
    "独立迁移": 4,
    "改口退出": 2,
}


def load_cases(path: Path | str | None = None) -> dict[str, Any]:
    source = Path(path) if path is not None else CASES_PATH
    return json.loads(source.read_text(encoding="utf-8"))


def _nonempty_text(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip())


def _nonempty_text_list(value: Any) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(_nonempty_text(item) for item in value)
    )


def validate_library(library: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(library, Mapping):
        return ["library must be a JSON object"]
    if library.get("schema") != SCHEMA:
        errors.append(f"schema must be {SCHEMA!r}")
    cases = library.get("cases")
    if not isinstance(cases, list):
        return [*errors, "cases must be a list"]
    if len(cases) != 30:
        errors.append(f"cases must contain exactly 30 entries, got {len(cases)}")

    counts: dict[str, int] = {}
    seen_ids: set[str] = set()
    for index, case in enumerate(cases):
        where = f"cases[{index}]"
        if not isinstance(case, Mapping):
            errors.append(f"{where} must be an object")
            continue
        case_id = case.get("id")
        if not _nonempty_text(case_id):
            errors.append(f"{where}: id must be a non-empty string")
        elif case_id in seen_ids:
            errors.append(f"duplicate case id: {case_id}")
        else:
            seen_ids.add(case_id)
            where = str(case_id)
        for key in ("title", "context"):
            if not _nonempty_text(case.get(key)):
                errors.append(f"{where}: {key} must be non-empty text")
        category = case.get("category")
        if not isinstance(category, str) or category not in REQUIRED_CATEGORIES:
            errors.append(f"{where}: unknown category {category!r}")
        else:
            counts[category] = counts.get(category, 0) + 1
        for key in ("criteria", "forbidden", "undetermined"):
            if not _nonempty_text_list(case.get(key)):
                errors.append(f"{where}: {key} must be a non-empty list of text")

        turns = case.get("turns")
        if not isinstance(turns, list) or len(turns) < 2:
            errors.append(f"{where}: turns must contain at least two turns")
            continue
        for turn_index, turn in enumerate(turns, 1):
            if not isinstance(turn, Mapping):
                errors.append(f"{where}: turn {turn_index} must be an object")
                continue
            if not _nonempty_text(turn.get("user")):
                errors.append(f"{where}: turn {turn_index} learner text missing")
            if not _nonempty_text(turn.get("coach")):
                errors.append(f"{where}: turn {turn_index} coach reply missing")

        key_turn = case.get("keyTurn")
        if (
            isinstance(key_turn, bool)
            or not isinstance(key_turn, int)
            or not 1 <= key_turn <= len(turns)
        ):
            errors.append(f"{where}: keyTurn must point at an existing turn")
            continue
        key = turns[key_turn - 1]
        if not isinstance(key, Mapping) or not _nonempty_text(
            key.get("learnerFollowup")
        ):
            errors.append(f"{where}: key turn must record learner follow-up")

        check = case.get("check")
        if not isinstance(check, Mapping):
            errors.append(f"{where}: check must be an object")
            continue
        if check.get("turn") != key_turn:
            errors.append(f"{where}: check.turn must equal keyTurn")
        if not _nonempty_text_list(check.get("userContainsAny")):
            errors.append(f"{where}: check.userContainsAny must be non-empty text")
        groups = check.get("replyContainsAllOf")
        if (
            not isinstance(groups, list)
            or not groups
            or any(not _nonempty_text_list(group) for group in groups)
        ):
            errors.append(
                f"{where}: check.replyContainsAllOf must be a non-empty list of groups"
            )
        if not _nonempty_text_list(check.get("replyForbidsAny")):
            errors.append(f"{where}: check.replyForbidsAny must be non-empty text")

    actual_categories = {key: counts.get(key, 0) for key in REQUIRED_CATEGORIES}
    if actual_categories != dict(REQUIRED_CATEGORIES):
        errors.append(
            "category counts must be "
            f"{dict(REQUIRED_CATEGORIES)}, got {actual_categories}"
        )
    declared = library.get("categories")
    if declared != actual_categories:
        errors.append("declared categories must equal the case category counts")
    boundary = library.get("evidenceBoundary")
    if not isinstance(boundary, Mapping):
        errors.append("evidenceBoundary must be an object")
    else:
        for key in ("rules", "replay", "realModel", "human"):
            if not _nonempty_text(boundary.get(key)):
                errors.append(f"evidenceBoundary.{key} must be non-empty text")
    return errors


def _git_rev(expression: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", expression],
            cwd=Path(__file__).resolve().parents[2],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.stdout.strip() or None


def _contains_any(text: str, terms: Sequence[str]) -> bool:
    folded = text.casefold()
    return any(term.casefold() in folded for term in terms)


def _matched_terms(text: str, terms: Sequence[str]) -> list[str]:
    folded = text.casefold()
    return [term for term in terms if term.casefold() in folded]


def _normalize_overrides(
    overrides: Mapping[str, Any] | None,
) -> dict[str, dict[int, str]]:
    normalized: dict[str, dict[int, str]] = {}
    if overrides is None:
        return normalized
    if not isinstance(overrides, Mapping):
        raise ValueError("transcript must be a JSON object keyed by case id")
    for case_id, turns in overrides.items():
        if not isinstance(turns, Mapping):
            raise ValueError(f"{case_id}: transcript turns must be an object")
        by_turn: dict[int, str] = {}
        for raw_turn, reply in turns.items():
            try:
                turn_number = int(raw_turn)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"{case_id}: invalid turn number {raw_turn!r}"
                ) from exc
            if not _nonempty_text(reply):
                raise ValueError(
                    f"{case_id}: turn {turn_number} reply must be non-empty"
                )
            by_turn[turn_number] = str(reply)
        normalized[str(case_id)] = by_turn
    return normalized


def _evaluate_case(
    case: Mapping[str, Any], overrides: Mapping[int, str]
) -> dict[str, Any]:
    key_turn = int(case["keyTurn"])
    check = case["check"]
    turns_result: list[dict[str, Any]] = []
    first_deviating_turn: int | None = None

    for turn_index, turn in enumerate(case["turns"], 1):
        user = str(turn["user"])
        coach = overrides.get(turn_index, str(turn["coach"]))
        deviations: list[str] = []
        forbidden = _matched_terms(coach, list(check["replyForbidsAny"]))
        if forbidden:
            deviations.append("禁止的可见回复: " + "、".join(forbidden))
        if turn_index == key_turn:
            if not _contains_any(user, list(check["userContainsAny"])):
                deviations.append("关键轮学习者原话未命中场景线索")
            missing_groups = [
                group
                for group in check["replyContainsAllOf"]
                if not _contains_any(coach, list(group))
            ]
            if missing_groups:
                deviations.append(
                    "可见回复缺少判据要素: "
                    + "；".join("/".join(group) for group in missing_groups)
                )
            if not _nonempty_text(turn.get("learnerFollowup")):
                deviations.append("关键轮缺少学习者后续表现")
        if deviations and first_deviating_turn is None:
            first_deviating_turn = turn_index
        turns_result.append(
            {
                "turn": turn_index,
                "user": user,
                "coach": coach,
                "learnerFollowup": turn.get("learnerFollowup"),
                "deviations": deviations,
            }
        )

    return {
        "caseId": case["id"],
        "category": case["category"],
        "title": case["title"],
        "context": case["context"],
        "keyTurn": key_turn,
        "criteria": list(case["criteria"]),
        "forbidden": list(case["forbidden"]),
        "undetermined": list(case["undetermined"]),
        "turns": turns_result,
        "firstDeviatingTurn": first_deviating_turn,
        "status": "PASS" if first_deviating_turn is None else "FAIL",
    }


def run_replay(
    library: Mapping[str, Any] | None = None,
    *,
    case_ids: Sequence[str] | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    loaded = library if library is not None else load_cases()
    rules_errors = validate_library(loaded)
    if rules_errors:
        raise ValueError("; ".join(rules_errors))
    cases = loaded["cases"]
    by_id = {
        str(case.get("id")): case
        for case in cases
        if isinstance(case, Mapping) and _nonempty_text(case.get("id"))
    }

    if case_ids is None:
        selected = cases
    else:
        unknown = [case_id for case_id in case_ids if case_id not in by_id]
        if unknown:
            raise ValueError(f"unknown case id: {', '.join(unknown)}")
        selected = [by_id[case_id] for case_id in case_ids]

    normalized_overrides = _normalize_overrides(overrides)
    for case_id, turn_overrides in normalized_overrides.items():
        if case_id not in by_id:
            raise ValueError(f"unknown case id in transcript: {case_id}")
        turn_count = len(by_id[case_id]["turns"])
        for turn_number in turn_overrides:
            if not 1 <= turn_number <= turn_count:
                raise ValueError(
                    f"{case_id}: turn {turn_number} is outside 1..{turn_count}"
                )

    if overrides is not None:
        if case_ids is not None:
            for case_id in case_ids:
                if not normalized_overrides.get(case_id):
                    raise ValueError(f"{case_id}: no matching transcript turns")
        if not any(normalized_overrides.values()):
            raise ValueError("transcript has no turns")

    results = [
        _evaluate_case(case, normalized_overrides.get(str(case["id"]), {}))
        for case in selected
        if isinstance(case, Mapping)
    ]
    failed = sum(1 for result in results if result["status"] == "FAIL")
    return {
        "schema": SCHEMA,
        "purpose": loaded.get("purpose") if isinstance(loaded, Mapping) else None,
        "candidate": {
            "gitSha": _git_rev("HEAD"),
            "gitTree": _git_rev("HEAD^{tree}"),
        },
        "evidence": {
            "rules": {
                "status": "PASS",
                "caseCount": len(cases),
                "categories": dict(REQUIRED_CATEGORIES),
                "problems": rules_errors,
            },
            "replay": {
                "status": "PASS" if failed == 0 else "FAIL",
                "scope": "all" if case_ids is None else "case",
                "caseCount": len(results),
                "passed": len(results) - failed,
                "failed": failed,
                "results": results,
            },
            "realModel": {
                "status": "NOT RUN",
                "reason": "本票无真实 Provider 调用，零模型请求。",
                "providerCalls": 0,
            },
            "human": {
                "status": "NOT RUN",
                "reason": "未招募真实学习者，不使用合成结果宣称学习收益。",
            },
        },
    }


def _print_case_detail(result: Mapping[str, Any]) -> None:
    print(
        f"case {result['caseId']} [{result['category']}] {result['title']} "
        f"key_turn={result['keyTurn']} verdict={result['status']}"
    )
    print(f"context: {result['context']}")
    for turn in result["turns"]:
        print(f"turn {turn['turn']} learner: {turn['user']}")
        print(f"turn {turn['turn']} coach: {turn['coach']}")
        if turn.get("learnerFollowup"):
            print(f"turn {turn['turn']} followup: {turn['learnerFollowup']}")
        for deviation in turn["deviations"]:
            print(f"turn {turn['turn']} deviation: {deviation}")
    print("criteria: " + " | ".join(result["criteria"]))
    print("forbidden: " + " | ".join(result["forbidden"]))
    print("undetermined: " + " | ".join(result["undetermined"]))
    print(
        "first_deviating_turn="
        + (
            str(result["firstDeviatingTurn"])
            if result["firstDeviatingTurn"] is not None
            else "none"
        )
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", help="replay one case id instead of all 30")
    parser.add_argument(
        "--transcript",
        help="JSON object {caseId: {turn: visible coach reply}} replacing turns",
    )
    parser.add_argument("--json", action="store_true", help="print JSON report")
    args = parser.parse_args(argv)

    overrides: Mapping[str, Any] | None = None
    if args.transcript:
        try:
            overrides = json.loads(Path(args.transcript).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"ERROR: cannot read transcript: {exc}", file=sys.stderr)
            return 2

    case_ids = [args.case] if args.case else None
    try:
        report = run_replay(case_ids=case_ids, overrides=overrides)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        candidate = report["candidate"]
        evidence = report["evidence"]
        rules = evidence["rules"]
        replay_block = evidence["replay"]
        print(f"candidate: sha={candidate['gitSha']} tree={candidate['gitTree']}")
        print(
            f"rules: {rules['status']} cases={rules['caseCount']} "
            f"categories={json.dumps(rules['categories'], ensure_ascii=False)}"
        )
        print(
            f"replay: {replay_block['status']} cases={replay_block['caseCount']} "
            f"passed={replay_block['passed']} failed={replay_block['failed']}"
        )
        print(
            f"real_model: {evidence['realModel']['status']} "
            f"provider_calls={evidence['realModel']['providerCalls']}"
        )
        print(f"human: {evidence['human']['status']}")
        for problem in rules["problems"]:
            print(f"RULE {problem}")
        for result in replay_block["results"]:
            if result["status"] == "FAIL":
                turn = result["turns"][int(result["firstDeviatingTurn"]) - 1]
                reasons = "; ".join(turn["deviations"])
                print(
                    f"FAIL {result['caseId']} turn={result['firstDeviatingTurn']} "
                    f"reasons={reasons}"
                )
        if args.case and replay_block["results"]:
            _print_case_detail(replay_block["results"][0])

    passed = (
        report["evidence"]["rules"]["status"] == "PASS"
        and report["evidence"]["replay"]["failed"] == 0
    )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
