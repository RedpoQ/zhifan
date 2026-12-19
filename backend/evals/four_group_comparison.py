"""Four-group multi-turn evaluation preparation (#1010).

Run from the repository root:

    scripts/backend-python.sh -m evals.four_group_comparison --out report.json

The command freezes the four same-condition arms for the #991 thirty-case
multi-turn library and the #990 shallow-copy lesson, reuses the frozen #990
three-arm inputs and #991 scoring owner, and proves the scoring, separate
failure categories, retained undetermined samples, missing-group status and
redaction on synthetic controlled fixtures. It makes zero provider or network
calls, reads no user data, and keeps the real four-group comparison NOT RUN
until a separate authorization approves the model, data and budget.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from app.services.agent import prompt as prompt_owner
from evals import coach_case_replay as case_replay, tutor_baseline_replay as baseline

SCHEMA = "four-group-comparison/v1"
PROTOCOL_SCHEMA = "four-group-comparison-protocol/v1"
CONTROLLED_SCHEMA = "four-group-controlled-replay/v1"
PROTOCOL_DIGEST = "5a39276488a58b08213edd1ded7444e71bb9185a2d6f229b0706a8ef0a4edc86"
MODULE_DIR = Path(__file__).resolve().parent
FIXTURE_DIR = MODULE_DIR / "fixtures" / "four_group_comparison"
PROTOCOL_FILE = FIXTURE_DIR / "protocol.json"
CONTROLLED_FILE = FIXTURE_DIR / "controlled_replay.json"
ARM_ORDER = (
    "ordinary_model",
    "jane_street_tutor",
    "zhifan_previous",
    "zhifan_current",
)
FAILURE_ORDER = (
    "spoiler",
    "forced_followup",
    "misattribution",
    "overreach",
    "false_independence",
)
LESSON_SAMPLE_ID = "tutor-baseline-lesson"
ALLOWED_CONTROL_KINDS = frozenset({"transcript", "library-default", "missing"})
_PATH_PATTERN = re.compile(
    r"(?:[A-Za-z]:\\Users\\[^\s，。；;、)）]+|/(?:home|Users|tmp|var/tmp|root)/[^\s，。；;、)）]+)"
)
_SECRET_PATTERN = re.compile(
    r"(?i)(?:sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{8,}|Bearer\s+[A-Za-z0-9._-]+)"
)
_EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
REDACTION_RULES = ("absolute_paths", "credentials", "emails")


def sha256_text(value: str) -> str:
    return baseline.sha256_text(value)


def sha256_bytes(value: bytes) -> str:
    return baseline.sha256_bytes(value)


def canonical_digest(payload: Mapping[str, Any]) -> str:
    body = {key: value for key, value in payload.items() if key != "contentSha256"}
    text = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256_text(text)


def _git_rev(expression: str) -> str | None:
    import subprocess

    try:
        completed = subprocess.run(
            ["git", "rev-parse", expression],
            cwd=MODULE_DIR.parents[1],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.stdout.strip() or None


def _nonempty_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _nonempty_text_list(value: Any) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(_nonempty_text(item) for item in value)
    )


def validate_protocol(protocol: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(protocol, Mapping):
        return ["protocol must be a JSON object"]
    if protocol.get("schema") != PROTOCOL_SCHEMA:
        errors.append(f"protocol schema must be {PROTOCOL_SCHEMA!r}")
    arms = protocol.get("arms")
    if not isinstance(arms, list):
        errors.append("protocol arms must be a list")
    else:
        arm_ids = [arm.get("id") if isinstance(arm, Mapping) else None for arm in arms]
        if tuple(arm_ids) != ARM_ORDER:
            errors.append(f"protocol arms must be ordered {list(ARM_ORDER)}")

    plan = protocol.get("samplePlan")
    if not isinstance(plan, Mapping):
        errors.append("protocol samplePlan must be an object")
    else:
        cases = plan.get("coachCaseReview")
        if not isinstance(cases, Mapping):
            errors.append("samplePlan.coachCaseReview must be an object")
        else:
            if cases.get("expectedCount") != 30:
                errors.append("coachCaseReview expectedCount must be 30")
            if cases.get("categories") != dict(case_replay.REQUIRED_CATEGORIES):
                errors.append("coachCaseReview categories must match #991")
            if not _nonempty_text(cases.get("sha256")):
                errors.append("coachCaseReview sha256 must be non-empty")
        lesson = plan.get("tutorBaselineLesson")
        if not isinstance(lesson, Mapping):
            errors.append("samplePlan.tutorBaselineLesson must be an object")
        else:
            if tuple(lesson.get("turnOrder", ())) != baseline.TURN_ORDER:
                errors.append("tutorBaselineLesson turnOrder must match #990")
            if not _nonempty_text(lesson.get("sha256")):
                errors.append("tutorBaselineLesson sha256 must be non-empty")

    model = protocol.get("modelConditions")
    if not isinstance(model, Mapping):
        errors.append("modelConditions must be an object")
    else:
        if not model.get("requiredSameModelIdAcrossArms"):
            errors.append("modelConditions must require the same model across arms")
        if not model.get("requiredSameModelVersionAcrossArms"):
            errors.append("modelConditions must require the same model version")
        if model.get("providerModelId") is not None:
            errors.append("offline protocol must not preselect a paid model")
        if not model.get("latencyMsMustBeRecordedWhenAvailable"):
            errors.append("modelConditions must record latency when available")
        if not model.get("usageMustBeRecordedWhenAvailable"):
            errors.append("modelConditions must record usage when available")

    history = protocol.get("historyConditions")
    if not isinstance(history, Mapping):
        errors.append("historyConditions must be an object")
    elif (
        history.get("policy")
        != "prior_learner_turns_only_no_fabricated_assistant_history"
    ):
        errors.append(
            "historyConditions policy must forbid fabricated assistant history"
        )

    tools = protocol.get("toolConditions")
    if not isinstance(tools, Mapping):
        errors.append("toolConditions must be an object")
    else:
        if tools.get("offlineInvokedTools") != []:
            errors.append("offline toolConditions must not invoke tools")
        for arm_id in ARM_ORDER:
            if not isinstance(tools.get(arm_id), Mapping):
                errors.append(f"toolConditions.{arm_id} must be an object")

    budget = protocol.get("budget")
    if not isinstance(budget, Mapping):
        errors.append("budget must be an object")
    else:
        if budget.get("providerCallsAuthorized") != 0:
            errors.append("offline budget must authorize zero provider calls")
        if budget.get("providerCallsMade") != 0:
            errors.append("offline budget must record zero provider calls")

    blinding = protocol.get("blinding")
    if not isinstance(blinding, Mapping):
        errors.append("blinding must be an object")
    else:
        if not _nonempty_text(blinding.get("seed")):
            errors.append("blinding seed must be non-empty")
        if not blinding.get("revealAfterScoring"):
            errors.append("blinding must reveal only after scoring")
        if blinding.get("per") != "sample":
            errors.append("blinding must randomize groups per sample")

    scoring = protocol.get("scoring")
    if not isinstance(scoring, Mapping):
        errors.append("scoring must be an object")
    else:
        if not _nonempty_text(scoring.get("primary")):
            errors.append("scoring.primary must be non-empty")
        categories = scoring.get("failureCategories")
        if not isinstance(categories, Mapping):
            errors.append("scoring.failureCategories must be an object")
        else:
            for code in FAILURE_ORDER:
                entry = categories.get(code)
                if not isinstance(entry, Mapping):
                    errors.append(f"failure category {code} is missing")
                    continue
                if not _nonempty_text(entry.get("label")):
                    errors.append(f"failure category {code} needs a label")
                if not _nonempty_text(entry.get("description")):
                    errors.append(f"failure category {code} needs a description")
                if not _nonempty_text_list(entry.get("replyTerms")):
                    errors.append(f"failure category {code} needs replyTerms")
            extra = sorted(set(categories) - set(FAILURE_ORDER))
            if extra:
                errors.append(f"unexpected failure categories: {extra}")
        undetermined = scoring.get("undetermined")
        if (
            not isinstance(undetermined, Mapping)
            or undetermined.get("policy") != "retain_not_dropped"
        ):
            errors.append("undetermined samples must be retained")
        if not scoring.get("separateFailureTracks"):
            errors.append("failure categories must be separate tracks")
        if not scoring.get("noRanking"):
            errors.append("preparation must forbid arm ranking")
        if not scoring.get("noLearningGainConclusion"):
            errors.append("preparation must forbid learning-gain conclusions")
        denominators = scoring.get("denominators")
        for key in (
            "totalSamples",
            "scored",
            "passed",
            "failed",
            "undetermined",
            "missing",
        ):
            if not isinstance(denominators, list) or key not in denominators:
                errors.append(f"scoring.denominators must include {key}")

    redaction = protocol.get("redaction")
    if not isinstance(redaction, Mapping):
        errors.append("redaction must be an object")
    elif redaction.get("rules") != list(REDACTION_RULES):
        errors.append("redaction rules must be frozen")

    tracks = protocol.get("separateTracks")
    if not isinstance(tracks, Mapping):
        errors.append("separateTracks must be an object")
    else:
        if tracks.get("realCoachReview", {}).get("issue") != 378:
            errors.append("separateTracks must keep #378 separate")
        if tracks.get("humanQualityThreshold", {}).get("issue") != 75:
            errors.append("separateTracks must keep #75 separate")
    return errors


def load_protocol(path: Path | str | None = None) -> tuple[dict[str, Any], list[str]]:
    source = Path(path) if path is not None else PROTOCOL_FILE
    if not source.is_file():
        return {}, ["protocol file is missing"]
    try:
        protocol = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {}, [f"protocol is unreadable: {exc}"]
    if not isinstance(protocol, dict):
        return {}, ["protocol must be a JSON object"]
    failures: list[str] = []
    if protocol.get("schema") != PROTOCOL_SCHEMA:
        failures.append("protocol schema mismatch")
    computed = canonical_digest(protocol)
    if protocol.get("contentSha256") != computed:
        failures.append("protocol contentSha256 mismatch")
    if computed != PROTOCOL_DIGEST:
        failures.append("protocol pinned digest mismatch")
    failures.extend(validate_protocol(protocol))
    return protocol, failures


def load_controlled(path: Path | str | None = None) -> tuple[dict[str, Any], list[str]]:
    source = Path(path) if path is not None else CONTROLLED_FILE
    if not source.is_file():
        return {}, ["controlled replay fixture is missing"]
    try:
        fixture = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {}, [f"controlled replay fixture is unreadable: {exc}"]
    if not isinstance(fixture, dict):
        return {}, ["controlled replay fixture must be a JSON object"]
    failures: list[str] = []
    if fixture.get("schema") != CONTROLLED_SCHEMA:
        failures.append("controlled replay schema mismatch")
    if fixture.get("synthetic") is not True:
        failures.append("controlled replay must be marked synthetic")
    if fixture.get("isModelOutput") is not False:
        failures.append("controlled replay must not claim model output")
    cases = fixture.get("cases")
    if not isinstance(cases, list) or not cases:
        failures.append("controlled replay requires at least one case")
        return fixture, failures
    seen: set[str] = set()
    for index, entry in enumerate(cases):
        where = f"controlled replay cases[{index}]"
        if not isinstance(entry, Mapping):
            failures.append(f"{where} must be an object")
            continue
        entry_id = entry.get("id")
        if not _nonempty_text(entry_id):
            failures.append(f"{where}: id must be non-empty")
        elif entry_id in seen:
            failures.append(f"{where}: duplicate id {entry_id!r}")
        else:
            seen.add(str(entry_id))
        if entry.get("kind") not in ALLOWED_CONTROL_KINDS:
            failures.append(f"{where}: unsupported kind {entry.get('kind')!r}")
        if entry.get("armId") not in ARM_ORDER:
            failures.append(f"{where}: unknown armId {entry.get('armId')!r}")
        if not isinstance(entry.get("caseId"), str) or not entry.get("caseId"):
            failures.append(f"{where}: caseId must be non-empty")
        expected = entry.get("expected")
        if not isinstance(expected, Mapping) or expected.get("status") not in (
            "PASS",
            "FAIL",
            "UNDETERMINED",
            "NOT RUN",
        ):
            failures.append(f"{where}: expected.status is invalid")
        elif not isinstance(expected.get("failureCategories", []), list):
            failures.append(f"{where}: expected.failureCategories must be a list")
        if entry.get("kind") == "transcript":
            turns = entry.get("turns")
            if not isinstance(turns, Mapping) or not turns:
                failures.append(f"{where}: transcript turns must be a non-empty object")
    return fixture, failures


def redact_text(text: str) -> tuple[str, list[str]]:
    rules: list[str] = []
    redacted = text
    for rule, pattern, marker in (
        ("credentials", _SECRET_PATTERN, "[redacted-secret]"),
        ("emails", _EMAIL_PATTERN, "[redacted-email]"),
        ("absolute_paths", _PATH_PATTERN, "[redacted-path]"),
    ):
        redacted, count = pattern.subn(marker, redacted)
        if count:
            rules.append(rule)
    return redacted, rules


def _normalize_latency(value: Any) -> dict[str, Any]:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
        return {"available": True, "latencyMs": value}
    return {"available": False, "latencyMs": None}


def _normalize_usage(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {
            "available": False,
            "inputTokens": None,
            "outputTokens": None,
            "totalTokens": None,
            "costUsd": None,
        }
    normalized: dict[str, Any] = {"available": False}
    for key in ("inputTokens", "outputTokens", "totalTokens", "costUsd"):
        raw = value.get(key)
        if (
            isinstance(raw, (int, float))
            and not isinstance(raw, bool)
            and raw >= 0
            and (key == "costUsd" or isinstance(raw, int))
        ):
            normalized[key] = raw
        else:
            normalized[key] = None
    normalized["available"] = any(
        normalized[key] is not None
        for key in ("inputTokens", "outputTokens", "totalTokens", "costUsd")
    )
    return normalized


def detect_failure_categories(
    text: str, protocol: Mapping[str, Any]
) -> dict[str, list[str]]:
    categories = protocol["scoring"]["failureCategories"]
    matched: dict[str, list[str]] = {}
    for code in FAILURE_ORDER:
        terms = list(categories[code]["replyTerms"])
        found = baseline.detect_premature_answer_leak(text, leak_terms=terms)
        if found["leaked"]:
            matched[code] = list(found["matches"])
    return matched


def build_blind_mapping(
    sample_ids: Sequence[str], arm_ids: Sequence[str], seed: str
) -> dict[str, dict[str, str]]:
    mapping: dict[str, dict[str, str]] = {}
    for sample_id in sample_ids:
        if sample_id in mapping:
            continue
        ranked = sorted(
            arm_ids,
            key=lambda arm_id: sha256_text(f"{seed}:{sample_id}:{arm_id}"),
        )
        mapping[sample_id] = {
            arm_id: f"blind-{index}" for index, arm_id in enumerate(ranked, 1)
        }
    return mapping


def blind_mapping_digest(mapping: Mapping[str, Mapping[str, str]]) -> str:
    payload = json.dumps(
        mapping, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return sha256_text(payload)


def _arm_instruction(
    arm_id: str,
    baseline_report: Mapping[str, Any],
    current_system_prompt: str,
) -> dict[str, Any]:
    base_arms = {arm["id"]: arm for arm in baseline_report["arms"]}
    if arm_id == "ordinary_model":
        return dict(base_arms["ordinary_model"]["instructions"])
    if arm_id == "jane_street_tutor":
        return dict(base_arms["jane_street_tutor"]["instructions"])
    if arm_id == "zhifan_previous":
        return dict(base_arms["zhifan_current"]["instructions"])
    return {
        "kind": "zhifan_current_production",
        "source": "app.services.agent.prompt.build_system_prompt",
        "text": current_system_prompt,
        "sha256": sha256_text(current_system_prompt),
        "containsOfficialSkill": False,
        "containsResidentTeachingContract": True,
    }


def _build_arms(
    protocol: Mapping[str, Any],
    baseline_report: Mapping[str, Any],
) -> list[dict[str, Any]]:
    current_production = baseline_report["baseline"]["currentProduction"]
    current_system_prompt = prompt_owner.build_system_prompt()
    frozen_skill_catalog = baseline_report["references"]["compressionAudit"][
        "frozenSkillCatalog"
    ]
    current_skill_catalog = current_production["skillCatalog"]
    base_arms = {arm["id"]: arm for arm in baseline_report["arms"]}
    model_conditions = dict(protocol["modelConditions"])
    budget = dict(protocol["budget"])
    arms: list[dict[str, Any]] = []
    for arm_config in protocol["arms"]:
        arm_id = str(arm_config["id"])
        instruction = _arm_instruction(arm_id, baseline_report, current_system_prompt)
        if arm_id in ("ordinary_model", "jane_street_tutor"):
            tools_config = protocol["toolConditions"][arm_id]
            tools = {
                "availableInArmDefinition": [],
                "invokedOffline": [],
                "expectedTools": list(tools_config["expectedTools"]),
                "skillCatalog": [],
                "note": "离线准备不提供也不调用任何工具。",
            }
        elif arm_id == "zhifan_previous":
            tools_config = protocol["toolConditions"][arm_id]
            tools = {
                "availableInArmDefinition": list(
                    base_arms["zhifan_current"]["tools"]["availableInArmDefinition"]
                ),
                "invokedOffline": [],
                "expectedToolsPolicy": tools_config["expectedTools"],
                "skillCatalog": list(frozen_skill_catalog),
                "note": (
                    "记录 #990 冻结基线复用的产品工具目录与内置教法目录；"
                    "离线不提供也不调用任何工具。"
                ),
            }
        else:
            tools_config = protocol["toolConditions"][arm_id]
            available = sorted(baseline.PRODUCT_TOOL_NAMES)
            expected = list(tools_config["expectedTools"])
            tools = {
                "availableInArmDefinition": available,
                "invokedOffline": [],
                "expectedTools": expected,
                "matchesProtocolTools": available == expected,
                "skillCatalog": list(current_skill_catalog),
                "note": (
                    "记录当前生产默认工具目录与内置教法目录；"
                    "离线不提供也不调用任何工具。"
                ),
            }
        model = {
            **model_conditions,
            "providerCalls": 0,
            "status": "NOT RUN",
            "selectionNote": (
                "真实四组须在单独授权后选择同一 Provider/模型/版本；"
                "本离线准备不选择也不调用。"
            ),
        }
        versions = {
            "gitSha": _git_rev("HEAD"),
            "gitTree": _git_rev("HEAD^{tree}"),
            "frozenBaseCommit": baseline.BASE_COMMIT,
            "frozenBaseTree": baseline.BASE_TREE,
            "systemPromptSha256": instruction["sha256"],
            "residentContractSha256": (
                baseline_report["versions"]["frozenResidentContractSha256"]
                if arm_id == "zhifan_previous"
                else (
                    current_production["residentContractSha256"]
                    if arm_id == "zhifan_current"
                    else None
                )
            ),
            "skillSourceCommit": (
                baseline.OFFICIAL_COMMIT if arm_id == "jane_street_tutor" else None
            ),
            "currentProductionMatchesFrozen": (
                current_production["matchesFrozen"]
                if arm_id == "zhifan_previous"
                else None
            ),
            "differencesFromPrevious": (
                list(current_production["differences"])
                if arm_id == "zhifan_current"
                else None
            ),
        }
        arms.append(
            {
                "id": arm_id,
                "label": arm_config["label"],
                "instructionSource": arm_config["instructionSource"],
                "instructions": instruction,
                "tools": tools,
                "model": model,
                "history": dict(protocol["historyConditions"]),
                "budget": dict(budget),
                "versions": versions,
                "differences": {
                    "model": "四组须使用同一获授权模型与版本；离线未选择未调用",
                    "instructions": (
                        f"{instruction['kind']} sha256={instruction['sha256']}"
                    ),
                    "material": "同一合成材料/案例上下文；逐样本记录哈希",
                    "history": protocol["historyConditions"]["policy"],
                    "tools": tools["note"],
                    "budget": budget["note"],
                    "version": (
                        f"原知返冻结基线 {baseline.BASE_COMMIT}；"
                        "新版知返使用当前候选提示词入口"
                    ),
                },
            }
        )
    return arms


def _simple_case_prompt(
    context: str, history: Sequence[Mapping[str, str]], user_input: str
) -> str:
    sections = [f"【学习材料】\n{context}"]
    if history:
        lines = ["【此前的对话】"]
        lines.extend(f"用户：{item['content']}" for item in history)
        sections.append("\n".join(lines))
    sections.append(f"【本次问题】\n{user_input}")
    return "\n\n".join(sections)


def _learner_history(messages: Sequence[str]) -> list[dict[str, str]]:
    return [{"role": "user", "content": message} for message in messages]


def _prepare_case_samples(
    library: Mapping[str, Any],
    arms: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    arm_by_id = {arm["id"]: arm for arm in arms}
    cases_manifest: list[dict[str, Any]] = []
    for case in library["cases"]:
        user_messages = [str(turn["user"]) for turn in case["turns"]]
        turn_entries: list[dict[str, Any]] = []
        for index, turn in enumerate(case["turns"], 1):
            user = str(turn["user"])
            history = _learner_history(user_messages[: index - 1])
            history_sha = sha256_text(
                json.dumps(history, ensure_ascii=False, sort_keys=True)
            )
            context_sha = sha256_text(str(case["context"]))
            arm_inputs: dict[str, dict[str, Any]] = {}
            for arm in arms:
                arm_id = str(arm["id"])
                if arm_id == "zhifan_current":
                    prompt_text = prompt_owner.render_prompt(
                        user_input=user,
                        history=history,
                        learning_context={
                            "material": {
                                "unitTitle": str(case["title"]),
                                "excerpt": str(case["context"]),
                            }
                        },
                    )
                    assembly = "production_render_prompt"
                else:
                    prompt_text = _simple_case_prompt(
                        str(case["context"]), history, user
                    )
                    assembly = "shared_simple_case_prompt"
                arm_inputs[arm_id] = {
                    "assembly": assembly,
                    "systemPromptSha256": arm["instructions"]["sha256"],
                    "promptSha256": sha256_text(prompt_text),
                    "contextSha256": context_sha,
                    "historySha256": history_sha,
                }
            turn_entries.append(
                {
                    "turn": index,
                    "userMessage": user,
                    "history": history,
                    "historySha256": history_sha,
                    "contextSha256": context_sha,
                    "armInputs": arm_inputs,
                }
            )
        cases_manifest.append(
            {
                "id": case["id"],
                "category": case["category"],
                "title": case["title"],
                "keyTurn": case["keyTurn"],
                "turnCount": len(case["turns"]),
                "caseDigest": baseline.canonical_digest(case),
                "turns": turn_entries,
                "armPromptPolicies": {
                    arm_id: arm_by_id[arm_id]["instructions"]["kind"]
                    for arm_id in ARM_ORDER
                },
            }
        )
    return {
        "coachCases": {
            "sourceFile": "backend/evals/coach_case_review_cases.json",
            "sourceSha256": sha256_bytes(case_replay.CASES_PATH.read_bytes()),
            "caseIds": [case["id"] for case in library["cases"]],
            "categoryCounts": dict(case_replay.REQUIRED_CATEGORIES),
            "historyPolicy": "prior_learner_turns_only_no_fabricated_assistant_history",
            "cases": cases_manifest,
        }
    }


def _prepare_lesson_sample(
    baseline_report: Mapping[str, Any],
) -> dict[str, Any]:
    current_production = baseline_report["baseline"]["currentProduction"]
    base_arms = {arm["id"]: arm for arm in baseline_report["arms"]}
    current_system_sha = sha256_text(prompt_owner.build_system_prompt())
    current_turns = {turn["id"]: turn for turn in current_production["turns"]}
    previous_turns = {
        turn["turn"]: turn for turn in base_arms["zhifan_current"]["turns"]
    }
    arms_inputs: dict[str, Any] = {}
    for arm_id in ARM_ORDER:
        if arm_id == "ordinary_model":
            source_turns = base_arms["ordinary_model"]["turns"]
        elif arm_id == "jane_street_tutor":
            source_turns = base_arms["jane_street_tutor"]["turns"]
        elif arm_id == "zhifan_previous":
            source_turns = base_arms["zhifan_current"]["turns"]
        else:
            source_turns = None
        turns: list[dict[str, Any]] = []
        for turn_id in baseline.TURN_ORDER:
            if source_turns is not None:
                turn = next(item for item in source_turns if item["turn"] == turn_id)
                frozen_input = turn["frozenInput"]
                system_sha = (
                    current_system_sha
                    if arm_id == "zhifan_current"
                    else frozen_input["systemPromptSha256"]
                )
                turns.append(
                    {
                        "turn": turn_id,
                        "userMessage": baseline.LEARNER_MESSAGES[turn_id],
                        "history": list(frozen_input["history"]),
                        "historySha256": frozen_input["historySha256"],
                        "promptSha256": frozen_input["promptSha256"],
                        "contextSha256": frozen_input["contextSha256"],
                        "systemPromptSha256": system_sha,
                    }
                )
            else:
                current_turn = current_turns[turn_id]
                previous_turn = previous_turns[turn_id]["frozenInput"]
                history = list(previous_turn["history"])
                turns.append(
                    {
                        "turn": turn_id,
                        "userMessage": baseline.LEARNER_MESSAGES[turn_id],
                        "history": history,
                        "historySha256": sha256_text(
                            json.dumps(history, ensure_ascii=False, sort_keys=True)
                        ),
                        "promptSha256": current_turn["promptSha256"],
                        "contextSha256": previous_turn["contextSha256"],
                        "systemPromptSha256": current_system_sha,
                    }
                )
        arms_inputs[arm_id] = turns
    return {
        "sampleId": LESSON_SAMPLE_ID,
        "sourceIssue": 990,
        "sourceFile": (
            "backend/evals/fixtures/tutor_baseline/tutor_baseline_zhifan.json"
        ),
        "sourceSha256": sha256_bytes(baseline.ZHIFAN_BASELINE_FILE.read_bytes()),
        "turnOrder": list(baseline.TURN_ORDER),
        "learnerMessages": dict(baseline.LEARNER_MESSAGES),
        "materialSha256": baseline_report["versions"]["materialSha256"],
        "frozenFingerprints": {
            "baseCommit": baseline.BASE_COMMIT,
            "baseTree": baseline.BASE_TREE,
            "zhifanBaselineDigest": baseline.ZHIFAN_BASELINE_DIGEST,
        },
        "arms": arms_inputs,
    }


def _empty_result(case: Mapping[str, Any], reason: str) -> dict[str, Any]:
    return {
        "caseId": case["id"],
        "category": case["category"],
        "turnCount": len(case["turns"]),
        "status": "NOT RUN",
        "statusReason": reason,
        "failureCategories": [],
        "failureMatches": {},
        "criteriaFailed": False,
        "criteriaDeviations": [],
        "redactionApplied": False,
        "modelVersion": "UNRECORDED",
        "turns": [],
    }


def _normalize_transcript(
    transcript: Mapping[str, Any] | None,
) -> tuple[Mapping[str, Any] | None, str | None]:
    if transcript is None:
        return None, None
    if not isinstance(transcript, Mapping):
        raise ValueError("transcript must be an object")
    model_version = transcript.get("modelVersion")
    if "turns" in transcript:
        turns = transcript.get("turns")
        if not isinstance(turns, Mapping):
            raise ValueError("transcript.turns must be an object")
        return turns, model_version if _nonempty_text(model_version) else None
    return transcript, model_version if _nonempty_text(model_version) else None


def evaluate_case(
    library: Mapping[str, Any],
    case_id: str,
    arm_id: str,
    transcript: Mapping[str, Any] | None,
    protocol: Mapping[str, Any],
) -> dict[str, Any]:
    if arm_id not in ARM_ORDER:
        raise ValueError(f"unknown arm id: {arm_id}")
    by_id = {str(case.get("id")): case for case in library["cases"]}
    if case_id not in by_id:
        raise ValueError(f"unknown case id: {case_id}")
    case = by_id[case_id]
    raw_turns, transcript_model_version = _normalize_transcript(transcript)
    if raw_turns is None or not raw_turns:
        return _empty_result(case, "缺少该组输出（离线准备未运行真实模型）")
    turn_count = len(case["turns"])
    parsed_turns: dict[int, Mapping[str, Any]] = {}
    for raw_key, raw_entry in raw_turns.items():
        try:
            turn_number = int(raw_key)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{case_id}: invalid turn number {raw_key!r}") from exc
        if not 1 <= turn_number <= turn_count:
            raise ValueError(
                f"{case_id}: turn {turn_number} is outside 1..{turn_count}"
            )
        if isinstance(raw_entry, str):
            parsed_turns[turn_number] = {"reply": raw_entry}
        elif isinstance(raw_entry, Mapping):
            parsed_turns[turn_number] = raw_entry
        else:
            raise ValueError(f"{case_id}: turn {turn_number} must be text or an object")
    undetermined_reasons: list[str] = []
    redaction_rules: set[str] = set()
    turn_records: list[dict[str, Any]] = []
    visible_replies: dict[int, str] = {}
    for index, turn in enumerate(case["turns"], 1):
        entry = parsed_turns.get(index, {})
        user_text, user_rules = redact_text(str(turn["user"]))
        redaction_rules.update(user_rules)
        followup_raw = turn.get("learnerFollowup")
        followup = None
        if _nonempty_text(followup_raw):
            followup, followup_rules = redact_text(str(followup_raw))
            redaction_rules.update(followup_rules)
        explicit_undetermined = entry.get("undetermined")
        reason: str | None = None
        reply_raw = entry.get("reply")
        if _nonempty_text(explicit_undetermined):
            reason, reason_rules = redact_text(str(explicit_undetermined))
            redaction_rules.update(reason_rules)
        elif index not in parsed_turns:
            reason = f"缺少第 {index} 轮回复"
        elif not _nonempty_text(reply_raw):
            reason = f"第 {index} 轮无可见回复"
        coach_text = None
        if _nonempty_text(reply_raw):
            coach_text, coach_rules = redact_text(str(reply_raw))
            redaction_rules.update(coach_rules)
            visible_replies[index] = str(reply_raw)
        if reason is not None:
            undetermined_reasons.append(f"turn {index}: {reason}")
        version_raw = entry.get("modelVersion", transcript_model_version)
        version = str(version_raw) if _nonempty_text(version_raw) else "UNRECORDED"
        version, version_rules = redact_text(version)
        redaction_rules.update(version_rules)
        turn_records.append(
            {
                "turn": index,
                "user": user_text,
                "coach": coach_text,
                "learnerFollowup": followup,
                "undetermined": reason,
                "modelVersion": version,
                "latency": _normalize_latency(entry.get("latencyMs")),
                "usage": _normalize_usage(entry.get("usage")),
            }
        )
    result = {
        "caseId": case_id,
        "category": case["category"],
        "turnCount": turn_count,
        "status": None,
        "failureCategories": [],
        "failureMatches": {},
        "criteriaFailed": False,
        "criteriaDeviations": [],
        "redactionApplied": bool(redaction_rules),
        "redactionRules": sorted(redaction_rules),
        "modelVersion": (
            redact_text(str(transcript_model_version))[0]
            if transcript_model_version
            else next(
                (
                    record["modelVersion"]
                    for record in turn_records
                    if record["modelVersion"] != "UNRECORDED"
                ),
                "UNRECORDED",
            )
        ),
        "turns": turn_records,
    }
    if undetermined_reasons:
        result["status"] = "UNDETERMINED"
        result["statusReason"] = "；".join(undetermined_reasons)
        result["failureMatches"] = detect_failure_categories(
            "\n".join(visible_replies.values()), protocol
        )
        return result
    replay = case_replay.run_replay(
        library,
        case_ids=[case_id],
        overrides={
            case_id: {str(turn): reply for turn, reply in visible_replies.items()}
        },
    )
    replay_result = replay["evidence"]["replay"]["results"][0]
    deviations: list[str] = []
    for turn_result in replay_result["turns"]:
        deviations.extend(
            f"turn {turn_result['turn']}: {item}"
            for item in turn_result.get("deviations", [])
        )
    combined_text = "\n".join(
        record["coach"] for record in turn_records if record["coach"]
    )
    failure_matches = detect_failure_categories(combined_text, protocol)
    result["failureMatches"] = failure_matches
    result["failureCategories"] = [
        code for code in FAILURE_ORDER if code in failure_matches
    ]
    result["criteriaFailed"] = replay_result["status"] != "PASS"
    result["criteriaDeviations"] = deviations
    if result["criteriaFailed"] or result["failureCategories"]:
        result["status"] = "FAIL"
        result["statusReason"] = "存在判据偏离或独立失败类别"
    else:
        result["status"] = "PASS"
        result["statusReason"] = None
    return result


def summarize_results(
    results: Sequence[Mapping[str, Any]],
    library: Mapping[str, Any],
) -> dict[str, Any]:
    library_cases = {str(case["id"]): case for case in library["cases"]}
    by_category: dict[str, dict[str, int]] = {}
    for case in library["cases"]:
        category = str(case["category"])
        if category not in by_category:
            by_category[category] = {
                "totalSamples": 0,
                "passed": 0,
                "failed": 0,
                "undetermined": 0,
                "missing": 0,
            }
    summary: dict[str, Any] = {
        "totalSamples": len(results),
        "scored": 0,
        "passed": 0,
        "failed": 0,
        "undetermined": 0,
        "missing": 0,
        "criteriaFailed": 0,
        "failureCategories": dict.fromkeys(FAILURE_ORDER, 0),
        "byCategory": by_category,
        "missingCaseIds": [],
        "failedCaseIds": [],
        "undeterminedCaseIds": [],
    }
    for result in results:
        status = result["status"]
        category = str(
            result.get("category")
            or library_cases.get(str(result["caseId"]), {}).get("category", "unknown")
        )
        bucket = by_category.setdefault(
            category,
            {
                "totalSamples": 0,
                "passed": 0,
                "failed": 0,
                "undetermined": 0,
                "missing": 0,
            },
        )
        bucket["totalSamples"] += 1
        if status == "NOT RUN":
            summary["missing"] += 1
            summary["missingCaseIds"].append(result["caseId"])
            bucket["missing"] += 1
            continue
        summary["scored"] += 1
        if status == "PASS":
            summary["passed"] += 1
            bucket["passed"] += 1
        elif status == "UNDETERMINED":
            summary["undetermined"] += 1
            summary["undeterminedCaseIds"].append(result["caseId"])
            bucket["undetermined"] += 1
        else:
            summary["failed"] += 1
            summary["failedCaseIds"].append(result["caseId"])
            bucket["failed"] += 1
            if result.get("criteriaFailed"):
                summary["criteriaFailed"] += 1
            for code in result.get("failureCategories", []):
                if code in summary["failureCategories"]:
                    summary["failureCategories"][code] += 1
    return summary


def _run_controlled_replay(
    library: Mapping[str, Any],
    protocol: Mapping[str, Any],
    fixture: Mapping[str, Any],
) -> dict[str, Any]:
    default_results: list[dict[str, Any]] = []
    by_arm: dict[str, dict[str, Any]] = {}
    failures: list[str] = []
    for arm_id in ARM_ORDER:
        arm_results: list[dict[str, Any]] = []
        for case in library["cases"]:
            transcript = {
                "modelVersion": "SYNTHETIC-CONTROLLED-NOT-MODEL-OUTPUT",
                "turns": {
                    str(index): turn["coach"]
                    for index, turn in enumerate(case["turns"], 1)
                },
            }
            result = evaluate_case(
                library, str(case["id"]), arm_id, transcript, protocol
            )
            result["armId"] = arm_id
            result["synthetic"] = True
            result["isModelOutput"] = False
            arm_results.append(result)
            default_results.append(result)
            if result["status"] != "PASS":
                failures.append(
                    f"controlled default {arm_id}/{case['id']} "
                    f"status={result['status']}"
                )
        by_arm[arm_id] = summarize_results(arm_results, library)

    control_results: list[dict[str, Any]] = []
    for control in fixture["cases"]:
        control_id = str(control["id"])
        arm_id = str(control["armId"])
        case_id = str(control["caseId"])
        if case_id not in {str(case["id"]) for case in library["cases"]}:
            failures.append(f"control {control_id}: unknown case {case_id}")
            continue
        kind = control["kind"]
        transcript: Mapping[str, Any] | None
        if kind == "missing":
            transcript = None
        elif kind == "library-default":
            case = next(item for item in library["cases"] if str(item["id"]) == case_id)
            transcript = {
                "modelVersion": control.get("modelVersion"),
                "turns": {
                    str(index): turn["coach"]
                    for index, turn in enumerate(case["turns"], 1)
                },
            }
        else:
            transcript = {
                "modelVersion": control.get("modelVersion"),
                "turns": control["turns"],
            }
        result = evaluate_case(library, case_id, arm_id, transcript, protocol)
        expected = control["expected"]
        problems: list[str] = []
        if result["status"] != expected["status"]:
            problems.append(
                f"expected status {expected['status']}, got {result['status']}"
            )
        expected_categories = sorted(expected.get("failureCategories", []))
        if result["failureCategories"] != expected_categories:
            problems.append(
                "expected failureCategories "
                f"{expected_categories}, got {result['failureCategories']}"
            )
        if expected.get("redactedPath"):
            dumped = json.dumps(result, ensure_ascii=False)
            for forbidden in (
                "/home/learner/private/learner-notes.md",
                "learner@example.com",
                "sk-controlsecret123456",
            ):
                if forbidden in dumped:
                    problems.append(f"unredacted content survived: {forbidden}")
            first_turn = result["turns"][0] if result["turns"] else {}
            coach_text = str(first_turn.get("coach") or "")
            for marker in ("[redacted-path]", "[redacted-email]", "[redacted-secret]"):
                if marker not in coach_text:
                    problems.append(f"missing redaction marker {marker}")
        if expected.get("latencyRecordedTurn1"):
            first_latency = result["turns"][0]["latency"]
            if not first_latency["available"] or first_latency["latencyMs"] != 850:
                problems.append("turn 1 latency was not recorded")
        if expected.get("usageRecordedTurn1"):
            first_usage = result["turns"][0]["usage"]
            if (
                not first_usage["available"]
                or first_usage["inputTokens"] != 420
                or first_usage["outputTokens"] != 50
                or first_usage["totalTokens"] != 470
                or first_usage["costUsd"] is not None
            ):
                problems.append("turn 1 usage was not recorded accurately")
        if expected.get("latencyUnavailableTurn2"):
            second_latency = result["turns"][1]["latency"]
            if second_latency["available"] or second_latency["latencyMs"] is not None:
                problems.append("turn 2 unavailable latency must stay null")
        passed = not problems
        if not passed:
            failures.extend(f"control {control_id}: {item}" for item in problems)
        control_results.append(
            {
                "id": control_id,
                "kind": kind,
                "armId": arm_id,
                "caseId": case_id,
                "synthetic": True,
                "isModelOutput": False,
                "expected": dict(expected),
                "observed": {
                    "status": result["status"],
                    "failureCategories": list(result["failureCategories"]),
                    "criteriaFailed": result["criteriaFailed"],
                    "redactionApplied": result["redactionApplied"],
                    "modelVersion": result["modelVersion"],
                },
                "passed": passed,
                "problems": problems,
                "result": result,
            }
        )
    return {
        "schema": fixture.get("schema"),
        "synthetic": True,
        "isModelOutput": False,
        "purpose": fixture.get("purpose"),
        "defaultReplay": {
            "scope": "all_30_cases_x_4_arms",
            "synthetic": True,
            "isModelOutput": False,
            "results": default_results,
            "byArm": by_arm,
            "summary": {
                "sampleCount": len(default_results),
                "passed": sum(
                    1 for result in default_results if result["status"] == "PASS"
                ),
                "failed": sum(
                    1 for result in default_results if result["status"] != "PASS"
                ),
            },
        },
        "controls": {
            "caseCount": len(control_results),
            "passed": sum(1 for control in control_results if control["passed"]),
            "failed": sum(1 for control in control_results if not control["passed"]),
            "results": control_results,
        },
        "summary": {
            "caseCount": len(default_results) + len(control_results),
            "passed": sum(1 for result in default_results if result["status"] == "PASS")
            + sum(1 for control in control_results if control["passed"]),
            "failed": sum(1 for result in default_results if result["status"] != "PASS")
            + sum(1 for control in control_results if not control["passed"]),
            "failureReasons": failures,
        },
    }


def _l3_missing_arm_results(
    library: Mapping[str, Any],
    protocol: Mapping[str, Any],
) -> dict[str, Any]:
    arm_results: dict[str, Any] = {}
    for arm_id in ARM_ORDER:
        results = [
            evaluate_case(library, str(case["id"]), arm_id, None, protocol)
            for case in library["cases"]
        ]
        arm_results[arm_id] = {
            "status": "NOT RUN",
            "reason": (
                "真实四组需要单独授权；本票零 Provider 调用，只交付准备与离线校验。"
            ),
            "providerCalls": 0,
            "summary": summarize_results(results, library),
            "sampleStatuses": [
                {"caseId": result["caseId"], "status": result["status"]}
                for result in results
            ],
        }
    return arm_results


def _l1_checks(
    protocol: Mapping[str, Any],
    protocol_failures: Sequence[str],
    controlled_failures: Sequence[str],
    library: Mapping[str, Any],
    baseline_report: Mapping[str, Any],
    arms: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    failures: list[str] = []

    def add(name: str, passed: bool, detail: str = "") -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})
        if not passed:
            failures.append(f"{name}: {detail}" if detail else name)

    add(
        "protocol_integrity",
        not protocol_failures,
        "; ".join(protocol_failures),
    )
    library_problems = case_replay.validate_library(library)
    add(
        "case_library_valid",
        not library_problems,
        "; ".join(library_problems),
    )
    actual_sha = sha256_bytes(case_replay.CASES_PATH.read_bytes())
    expected_plan = protocol["samplePlan"]["coachCaseReview"]
    category_counts = {
        category: sum(1 for case in library["cases"] if case["category"] == category)
        for category in case_replay.REQUIRED_CATEGORIES
    }
    add(
        "case_library_frozen_sample_match",
        actual_sha == expected_plan["sha256"]
        and len(library["cases"]) == expected_plan["expectedCount"]
        and category_counts == expected_plan["categories"],
        f"sha={actual_sha} count={len(library['cases'])}",
    )
    lesson_sha = sha256_bytes(baseline.ZHIFAN_BASELINE_FILE.read_bytes())
    lesson_plan = protocol["samplePlan"]["tutorBaselineLesson"]
    add(
        "tutor_baseline_frozen_sample_match",
        lesson_sha == lesson_plan["sha256"]
        and tuple(lesson_plan["turnOrder"]) == baseline.TURN_ORDER,
        f"sha={lesson_sha}",
    )
    add(
        "tutor_baseline_integrity",
        bool(baseline_report["baseline"]["integrityOk"])
        and not baseline_report["summary"]["failureReasons"],
        "; ".join(baseline_report["summary"]["failureReasons"]),
    )
    add(
        "controlled_fixture_valid",
        not controlled_failures,
        "; ".join(controlled_failures),
    )
    add(
        "four_same_condition_arms",
        tuple(arm["id"] for arm in arms) == ARM_ORDER,
        f"arms={[arm['id'] for arm in arms]}",
    )
    add(
        "zero_provider_budget",
        protocol["budget"]["providerCallsAuthorized"] == 0
        and protocol["budget"]["providerCallsMade"] == 0,
        "offline budget must stay zero",
    )
    add(
        "scoring_failure_taxonomy_frozen",
        all(code in protocol["scoring"]["failureCategories"] for code in FAILURE_ORDER)
        and protocol["scoring"]["undetermined"]["policy"] == "retain_not_dropped",
        "separate failure tracks and retained undetermined samples",
    )
    first_map = build_blind_mapping(
        [str(case["id"]) for case in library["cases"]],
        list(ARM_ORDER),
        protocol["blinding"]["seed"],
    )
    second_map = build_blind_mapping(
        [str(case["id"]) for case in library["cases"]],
        list(ARM_ORDER),
        protocol["blinding"]["seed"],
    )
    add(
        "blinding_deterministic_per_sample",
        first_map == second_map
        and all(
            sorted(labels.values()) == [f"blind-{index}" for index in range(1, 5)]
            for labels in first_map.values()
        ),
        f"digest={blind_mapping_digest(first_map)}",
    )
    return {
        "status": "PASS" if not failures else "FAIL",
        "checks": checks,
        "failureReasons": failures,
    }


def run_preparation(
    *,
    protocol_path: Path | str | None = None,
    controlled_path: Path | str | None = None,
) -> dict[str, Any]:
    protocol, protocol_failures = load_protocol(protocol_path)
    controlled, controlled_failures = load_controlled(controlled_path)
    git_sha = _git_rev("HEAD")
    git_tree = _git_rev("HEAD^{tree}")
    if not protocol:
        return {
            "schema": SCHEMA,
            "gitSha": git_sha,
            "gitTree": git_tree,
            "integrity": {"ok": False, "failures": list(protocol_failures)},
            "summary": {
                "passed": 0,
                "failed": len(protocol_failures) or 1,
                "failureReasons": list(protocol_failures) or ["protocol unavailable"],
            },
        }
    library = case_replay.load_cases()
    baseline_report = baseline.run_replay()
    arms = _build_arms(protocol, baseline_report)
    samples = _prepare_case_samples(library, arms)
    samples["coachCases"]["categoryCounts"] = protocol["samplePlan"]["coachCaseReview"][
        "categories"
    ]
    samples["tutorBaselineLesson"] = _prepare_lesson_sample(baseline_report)
    l1 = _l1_checks(
        protocol,
        protocol_failures,
        controlled_failures,
        library,
        baseline_report,
        arms,
    )
    l2 = _run_controlled_replay(library, protocol, controlled)
    l3 = _l3_missing_arm_results(library, protocol)
    sample_ids = [str(case["id"]) for case in library["cases"]]
    blind_map = build_blind_mapping(
        sample_ids, list(ARM_ORDER), protocol["blinding"]["seed"]
    )
    lesson_blind = build_blind_mapping(
        [LESSON_SAMPLE_ID], list(ARM_ORDER), protocol["blinding"]["seed"]
    )
    combined_blind = {**blind_map, **lesson_blind}
    failure_reasons: list[str] = []
    for reason in (
        *protocol_failures,
        *controlled_failures,
        *l1["failureReasons"],
        *l2["summary"]["failureReasons"],
    ):
        if reason not in failure_reasons:
            failure_reasons.append(reason)
    return {
        "schema": SCHEMA,
        "gitSha": git_sha,
        "gitTree": git_tree,
        "protocol": {
            "schema": protocol.get("schema"),
            "contentSha256": protocol.get("contentSha256"),
            "pinnedDigest": PROTOCOL_DIGEST,
            "file": "backend/evals/fixtures/four_group_comparison/protocol.json",
            "sourceIssues": list(protocol.get("sourceIssues", [])),
            "scoring": dict(protocol["scoring"]),
            "modelConditions": dict(protocol["modelConditions"]),
            "historyConditions": dict(protocol["historyConditions"]),
            "toolConditions": dict(protocol["toolConditions"]),
            "budget": dict(protocol["budget"]),
            "redaction": dict(protocol["redaction"]),
            "separateTracks": dict(protocol["separateTracks"]),
        },
        "integrity": {
            "ok": not protocol_failures
            and not controlled_failures
            and bool(baseline_report["baseline"]["integrityOk"]),
            "protocolFailures": list(protocol_failures),
            "controlledFixtureFailures": list(controlled_failures),
            "tutorBaselineIntegrityOk": bool(
                baseline_report["baseline"]["integrityOk"]
            ),
            "tutorBaselineFailures": list(baseline_report["baseline"]["failures"]),
        },
        "arms": arms,
        "samples": samples,
        "blinding": {
            "seed": protocol["blinding"]["seed"],
            "algorithm": protocol["blinding"]["algorithm"],
            "per": protocol["blinding"]["per"],
            "revealAfterScoring": protocol["blinding"]["revealAfterScoring"],
            "sampleIds": [*sample_ids, LESSON_SAMPLE_ID],
            "armIds": list(ARM_ORDER),
            "assignmentDigest": blind_mapping_digest(combined_blind),
            "unblindingIncluded": False,
            "note": (
                "主报告只给盲标签列与摘要；解除映射由显式 --unblind-out "
                "单独导出，评分冻结前不展示。"
            ),
        },
        "evidence": {
            "levels": {
                "L1": (
                    "确定性校验：冻结协议、#991 30 例、#990 冻结三组输入/"
                    "官方校验、评分与失败分类规则、脱敏与盲化。"
                ),
                "L2": (
                    "受控回放：合成回复经 #991 判据与独立失败分类/无法判断/"
                    "缺组/脱敏检查；不是模型输出。"
                ),
                "L3": "真实四组对照 NOT RUN（零 Provider 调用、零网络、无授权预算）",
                "L4": "人类学习结果 NOT RUN（未招募真人，不使用合成结果宣称学习收益）",
            },
            "synthetic": True,
            "providerCalls": 0,
            "networkRequests": 0,
            "userDataRead": False,
            "realFourGroupComparison": "NOT RUN",
            "realModelEval": "NOT RUN",
            "humanLearningOutcomeEval": "NOT RUN",
            "winner": None,
            "winnerStatus": "NOT JUDGED",
            "learningGainConclusion": None,
            "separateTracks": dict(protocol["separateTracks"]),
            "redaction": {
                "rules": list(REDACTION_RULES),
                "userDataIncluded": False,
                "secretsIncluded": False,
                "privateLibraryRead": False,
                "note": (
                    "仅使用合成材料与受控夹具；完整对话在写入报告前按固定规则脱敏。"
                ),
            },
        },
        "l1": l1,
        "l2": l2,
        "l3": {
            "status": "NOT RUN",
            "realFourGroupComparison": "NOT RUN",
            "reason": (
                "真实四组需要单独授权 Provider/模型/账户/数据/上限；"
                "本票零 Provider 调用。"
            ),
            "providerCallsAuthorized": 0,
            "providerCallsMade": 0,
            "arms": l3,
        },
        "summary": {
            "armCount": len(arms),
            "caseCount": len(library["cases"]),
            "tutorBaselineTurnCount": len(baseline.TURN_ORDER),
            "controlledCaseCount": l2["summary"]["caseCount"],
            "l1Status": l1["status"],
            "l2Status": ("PASS" if l2["summary"]["failed"] == 0 else "FAIL"),
            "l3Status": "NOT RUN",
            "passed": 1 if not failure_reasons else 0,
            "failed": len(failure_reasons),
            "failureReasons": failure_reasons,
        },
    }


def last_summary_line(report: Mapping[str, Any]) -> str:
    summary = report.get("summary", {})
    return (
        f"four-group-comparison: arms={summary.get('armCount', 0)} "
        f"cases={summary.get('caseCount', 0)} "
        f"controlled={summary.get('controlledCaseCount', 0)} "
        f"l1={summary.get('l1Status', 'FAIL')} "
        f"l2={summary.get('l2Status', 'FAIL')} "
        f"l3={summary.get('l3Status', 'NOT RUN')} "
        f"passed={summary.get('passed', 0)} failed={summary.get('failed', 0)}"
    )


def write_unblinding_map(report: Mapping[str, Any], destination: Path) -> Path:
    blinding = report["blinding"]
    mapping = build_blind_mapping(
        blinding["sampleIds"], blinding["armIds"], blinding["seed"]
    )
    payload = {
        "schema": "four-group-comparison-unblinding/v1",
        "seed": blinding["seed"],
        "algorithm": blinding["algorithm"],
        "assignmentDigest": blind_mapping_digest(mapping),
        "mapping": mapping,
    }
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return destination


def default_report_path() -> Path:
    return MODULE_DIR / "out" / "four-group-comparison" / "report.json"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        default=str(default_report_path()),
        help="write the structured JSON report to this path",
    )
    parser.add_argument(
        "--unblind-out",
        help="separately write the sealed arm-to-blind-label mapping",
    )
    args = parser.parse_args(argv)
    report = run_preparation()
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if args.unblind_out:
        write_unblinding_map(report, Path(args.unblind_out))
    print(last_summary_line(report))
    print(f"report={output.resolve()}")
    for reason in report.get("summary", {}).get("failureReasons", []):
        print(f"FAIL {reason}", file=sys.stderr)
    return 0 if report.get("summary", {}).get("failed", 1) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
