"""Controlled live-model teaching evaluation plan and report contract (#1031).

This module defines the fixed sample set, Legacy/Adaptive input assembly,
authorization and budget checks, blind scoring and report contract for the
controlled real-model workflow. Dry-run and regression paths never call a
Provider: callers inject a sender, and the default CLI path is a local plan.
Real model execution requires explicit authorization, a positive call limit and
budget, provider/model selection, an authorization statement and a resolved run
HEAD. Any missing configuration, over-limit plan, missing result or invalid
model response fails closed without retries and records remaining cases as
NOT RUN.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from evals import (
    four_group_comparison as four_group,
    harness_input_diff as input_diff,
    teaching_behavior_eval as eval_set,
    teaching_behavior_scorer as scorer,
)

SCHEMA = "live-model-teaching-eval/v1"
UNBLIND_SCHEMA = "live-model-teaching-eval-unblinding/v1"
ISSUE = 1031
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT_DIR = ROOT / "backend" / "evals" / "out" / "live-model-teaching-eval"
DEFAULT_SAMPLE_SET = "teaching-behavior-dev"
DEFAULT_BLIND_SEED = "live-model-teaching-eval-1031-v1"
ARM_IDS = ("legacy", "adaptive")
ARM_LABELS = {
    "legacy": "C1 Legacy：确定性技能路由，无每 run 技能目录",
    "adaptive": "C2 Adaptive：进程内技能选择 + 每 run 技能目录 + #1024 事实信封",
}
ARM_INPUT_KEYS = {"legacy": "c1", "adaptive": "c2"}
SAMPLE_SETS = {
    "teaching-behavior-dev": "dev",
    "teaching-behavior-validation": "validation",
    "teaching-behavior-public": "public",
}
REQUIRED_RUN_FIELDS = (
    "enableRealModel",
    "allowRealModelCost",
    "providerProfile",
    "model",
    "maxCalls",
    "budgetUsd",
    "authorizationStatement",
    "runHead",
)
EVIDENCE_LEVELS = {
    "L1": {
        "status": "PASS",
        "note": "纯本地确定性检查：固定样本哈希、Legacy/Adaptive 输入装配与哈希、授权与预算预检。",
    },
    "L2": {
        "status": "NOT RUN",
        "note": "受控真实模型调用需显式授权；本报告不把合成夹具或干跑计划当作模型输出。",
    },
    "L3": {
        "status": "NOT RUN",
        "note": "真实模型教学行为默认 NOT RUN；仅显式授权的手动/定时运行会调用 Provider。",
    },
    "L4": {
        "status": "NOT RUN",
        "note": "无真人学习者数据，不形成任何学习收益结论。",
    },
}

Sender = Callable[[Mapping[str, Any]], Mapping[str, Any]]


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def sha256_json(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256_text(text)


def _git_rev(expression: str) -> str | None:
    result = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--verify", expression],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def resolve_run_head(requested: str = "HEAD") -> dict[str, Any]:
    ref = requested.strip() or "HEAD"
    if ref != "HEAD" and not re.fullmatch(r"[0-9a-f]{40}", ref):
        return {
            "requested": requested,
            "head": None,
            "tree": None,
            "resolved": False,
            "error": (
                "run HEAD must be HEAD or a full 40-character lowercase commit SHA: "
                f"{requested!r}"
            ),
        }
    head = _git_rev(f"{ref}^{{commit}}")
    if head is None:
        return {
            "requested": requested,
            "head": None,
            "tree": None,
            "resolved": False,
            "error": f"run HEAD is not a resolvable commit: {requested!r}",
        }
    tree = _git_rev(f"{head}^{{tree}}")
    return {
        "requested": requested,
        "head": head,
        "tree": tree,
        "resolved": tree is not None,
        "error": None if tree is not None else f"cannot resolve tree for {head}",
    }


def load_sample_set(sample_set_id: str = DEFAULT_SAMPLE_SET) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if sample_set_id not in SAMPLE_SETS:
        raise ValueError(
            f"unknown sample set {sample_set_id!r}; choose one of {sorted(SAMPLE_SETS)}"
        )
    split = SAMPLE_SETS[sample_set_id]
    library = eval_set.load_public_library()
    if split == "public":
        cases = [*eval_set.load_cases("dev"), *eval_set.load_cases("validation")]
    else:
        cases = eval_set.load_cases(split)
    ids = [str(case["id"]) for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("sample set contains duplicate case ids")
    content = {
        "schema": "live-model-teaching-eval-sample-set/v1",
        "sampleSet": sample_set_id,
        "split": split,
        "datasetVersion": library.get("datasetVersion"),
        "cases": cases,
    }
    return cases, {
        "id": sample_set_id,
        "split": split,
        "datasetVersion": library.get("datasetVersion"),
        "caseIds": ids,
        "count": len(cases),
        "contentSha256": sha256_json(content),
    }


def _case_scenario(case: Mapping[str, Any]) -> input_diff.Scenario:
    case_id = str(case["id"])
    context = case.get("context") or {}
    mode = context.get("teachingMode") or "guided"
    if mode not in {item.value for item in input_diff.TeachingMode}:
        mode = "guided"
    material = input_diff._material(
        document_id=f"doc-{case_id}",
        unit_id=f"unit-{case_id}",
        revision=f"rev-{case_id}-1",
        document_title=str(case.get("title") or case_id),
        unit_title=str(case.get("scenarioLabel") or case_id),
        excerpt=str(context.get("material") or ""),
    )
    goal = input_diff._goal(
        goal_id=f"goal-{case_id}",
        name=str(case.get("scenarioLabel") or case_id),
        description=str(case.get("expectedUserGoal") or ""),
    )
    thread = input_diff._thread(
        thread_id=f"thread-{case_id}",
        revision=1,
        title=str(case.get("title") or case_id),
        problem_statement=str(case.get("expectedUserGoal") or ""),
        note_state="none",
        source_state="none",
    )
    learning_context = input_diff._context(goal=goal, material=material, thread=thread)
    history = tuple(
        {"role": str(item.get("role") or "user"), "content": str(item.get("content") or "")}
        for item in (case.get("history") or [])
    )
    return input_diff.Scenario(
        id=case_id,
        category=str(case.get("scenario") or "teaching_behavior"),
        title=str(case.get("title") or case_id),
        input=str(case.get("input") or ""),
        requested_mode=mode,
        history=history,
        learning_context=learning_context,
        notes="synthetic #1028 teaching-behaviour case; not model output",
    )


def assemble_case_inputs(cases: Sequence[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    assembled: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for case in cases:
        case_id = str(case["id"])
        scenario = _case_scenario(case)
        report = input_diff.build_report([scenario])
        row = report["scenarios"][0]
        if row["status"] != "COMPLETED" or not row["permissionAssertionPassed"]:
            failures.append(
                {
                    "caseId": case_id,
                    "failureType": "input_assembly_failed",
                    "detail": {
                        "status": row.get("status"),
                        "permissionAssertionPassed": row.get("permissionAssertionPassed"),
                        "permissionWideningError": row.get("permissionWideningError"),
                        "missing": row.get("missing"),
                    },
                }
            )
            continue
        arms: dict[str, dict[str, Any]] = {}
        for arm_id in ARM_IDS:
            arm_report = row[ARM_INPUT_KEYS[arm_id]]
            visible = arm_report["modelVisibleInput"]
            request = {
                "systemPrompt": str(visible["systemPrompt"]),
                "userPrompt": str(visible["userPrompt"]),
                "history": list(visible["history"]["messages"]),
            }
            arms[arm_id] = {
                "armId": arm_id,
                "label": ARM_LABELS[arm_id],
                "inputSha256": sha256_json(visible),
                "componentDigests": dict(arm_report["digests"]),
                "request": request,
            }
        assembled.append(
            {
                "caseId": case_id,
                "split": str(case.get("split")),
                "arms": arms,
                "inputDigestSha256": sha256_json(
                    {arm_id: arms[arm_id]["inputSha256"] for arm_id in ARM_IDS}
                ),
                "inputComparison": {
                    "inputCollapsed": bool(row["inputCollapsed"]),
                    "differingFields": list(row["differingFields"]),
                    "permissionAssertionPassed": bool(row["permissionAssertionPassed"]),
                    "factDifferenceCount": len(row["factDifferences"]),
                    "teachingStrategyDifferenceCount": len(row["teachingStrategyDifferences"]),
                    "permissionDifferenceCount": len(row["permissionDifferences"]),
                },
            }
        )
    return assembled, failures


def _public_inputs(assembled: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    cases = [
        {
            "caseId": row["caseId"],
            "split": row["split"],
            "inputDigestSha256": row["inputDigestSha256"],
            "arms": {
                arm_id: {
                    "label": row["arms"][arm_id]["label"],
                    "inputSha256": row["arms"][arm_id]["inputSha256"],
                    "componentDigests": row["arms"][arm_id]["componentDigests"],
                }
                for arm_id in ARM_IDS
            },
            "inputComparison": dict(row["inputComparison"]),
        }
        for row in assembled
    ]
    return {
        "hashAlgorithm": "sha256",
        "arms": list(ARM_IDS),
        "cases": cases,
        "caseCount": len(cases),
        "overallSha256": sha256_json(
            {row["caseId"]: row["inputDigestSha256"] for row in assembled}
        ),
    }


def build_plan(
    *,
    sample_set_id: str = DEFAULT_SAMPLE_SET,
    run_head: str = "HEAD",
    blind_seed: str = DEFAULT_BLIND_SEED,
    provider_profile: str = "",
    model: str = "",
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    cases, sample_meta = load_sample_set(sample_set_id)
    head = resolve_run_head(run_head)
    assembled, input_failures = assemble_case_inputs(cases)
    planned_calls = len(assembled) * len(ARM_IDS)
    blind_map = four_group.build_blind_mapping(
        [str(case["id"]) for case in cases], list(ARM_IDS), blind_seed
    )
    inputs = _public_inputs(assembled)
    fingerprint_payload = {
        "schema": SCHEMA,
        "arms": list(ARM_IDS),
        "blindSeed": blind_seed,
        "sampleSet": sample_meta,
        "runHead": {"head": head["head"], "tree": head["tree"]},
        "inputsSha256": inputs["overallSha256"],
        "providerProfile": provider_profile or None,
        "model": model or None,
    }
    report = {
        "schema": SCHEMA,
        "issue": ISSUE,
        "mode": "dry-run",
        "status": "DRY RUN",
        "failClosed": False,
        "failClosedReasons": [],
        "evaluationFingerprint": sha256_json(fingerprint_payload),
        "provider": {
            "profile": None,
            "requestedModel": None,
            "modelVersion": None,
            "responseModels": [],
            "note": "NOT RUN：未配置真实 Provider；干跑只记录参数合同。",
        },
        "sampleSet": sample_meta,
        "runHead": head,
        "arms": [
            {"id": arm_id, "label": ARM_LABELS[arm_id]} for arm_id in ARM_IDS
        ],
        "inputs": inputs,
        "authorization": {
            "enableRealModel": False,
            "allowRealModelCost": False,
            "providerProfile": None,
            "model": None,
            "maxCalls": 0,
            "budgetUsd": 0,
            "authorizationStatement": None,
            "authorized": False,
            "problems": ["dry-run: real model execution is not enabled"],
        },
        "budget": {
            "providerCallsAuthorized": 0,
            "providerCallsPlanned": planned_calls,
            "providerCallsMade": 0,
            "maxCalls": 0,
            "budgetUsd": 0,
            "inputTokens": 0,
            "outputTokens": 0,
            "estimatedSpendUsd": 0,
            "costComplete": True,
            "withinBudget": True,
            "retries": 0,
            "autoRetry": False,
            "note": "干跑不发出任何 Provider/网络请求；调用计划见 providerCallsPlanned。",
        },
        "modelInvocation": {
            "status": "NOT RUN",
            "reason": "dry-run plan only; no Provider call",
            "callsPlanned": planned_calls,
            "callsMade": 0,
            "retries": 0,
        },
        "blinding": {
            "seed": blind_seed,
            "algorithm": "sha256-sort-before-scoring",
            "assignmentDigest": four_group.blind_mapping_digest(blind_map),
            "unblindingIncluded": False,
            "sealedMappingReadByScorer": False,
        },
        "denominators": {
            "sampleCases": len(cases),
            "arms": len(ARM_IDS),
            "plannedCalls": planned_calls,
            "completedCalls": 0,
            "scoredRecords": 0,
            "dimensionDenominator": 0,
            "missing": planned_calls,
            "failed": len(input_failures),
            "error": 0,
            "undetermined": 0,
            "notRun": planned_calls,
        },
        "scoring": {
            "status": "NOT RUN",
            "blindInput": {
                "groupFieldsRejected": True,
                "sealedMappingRead": False,
            },
            "recordsTotal": 0,
            "recordsScored": 0,
            "dimensionDenominator": 0,
            "dimensionSummary": {},
            "cases": [],
        },
        "cases": [
            {
                "caseId": str(case["id"]),
                "split": str(case.get("split")),
                "status": "NOT RUN",
                "callsPlanned": len(ARM_IDS),
                "callsMade": 0,
                "runs": {},
                "blindScoring": {},
            }
            for case in cases
        ],
        "evidenceLevels": copy.deepcopy(EVIDENCE_LEVELS),
        "failures": list(input_failures),
        "boundary": (
            "固定样本为 #1028 合成教学行为案例；干跑只做本地输入装配与哈希，"
            "不调用真实模型、不写正式数据库、不产生学习收益结论。"
        ),
    }
    if not head["resolved"]:
        report["status"] = "NOT RUN"
        report["failClosed"] = True
        report["failClosedReasons"].append(str(head["error"]))
        report["failures"].append(
            {
                "caseId": "runHead",
                "failureType": "run_head_unresolved",
                "detail": head["error"],
            }
        )
    if input_failures:
        report["status"] = "NOT RUN"
        report["failClosed"] = True
        report["failClosedReasons"].append("input assembly failed")
    return report, assembled, cases


def authorization_problems(
    *,
    enable_real_model: bool,
    allow_real_model_cost: bool,
    provider_profile: str,
    model: str,
    max_calls: Any,
    budget_usd: Any,
    statement: str,
    planned_calls: int,
) -> list[str]:
    problems: list[str] = []
    if not enable_real_model:
        problems.append("real model execution was not explicitly enabled")
    if not allow_real_model_cost:
        problems.append("allow_real_model_cost is False")
    if not str(provider_profile or "").strip():
        problems.append("provider_profile is empty")
    if not str(model or "").strip():
        problems.append("model is empty")
    if not isinstance(max_calls, int) or isinstance(max_calls, bool) or max_calls <= 0:
        problems.append("max_calls must be a positive integer")
    elif planned_calls > max_calls:
        problems.append(
            f"planned calls {planned_calls} exceed max_calls={max_calls}"
        )
    if (
        not isinstance(budget_usd, (int, float))
        or isinstance(budget_usd, bool)
        or float(budget_usd) <= 0
    ):
        problems.append("budget_usd must be a positive number")
    if not str(statement or "").strip():
        problems.append("authorization statement must record who approved the spend")
    return problems


def _run_parameters(
    *,
    sample_set_id: str,
    run_head: str,
    provider_profile: str,
    model: str,
    max_calls: int,
    budget_usd: float,
    statement: str,
    blind_seed: str,
) -> dict[str, Any]:
    return {
        "sampleSet": sample_set_id,
        "runHead": run_head,
        "providerProfile": provider_profile,
        "model": model,
        "maxCalls": max_calls,
        "budgetUsd": budget_usd,
        "authorizationStatement": statement,
        "blindSeed": blind_seed,
        "arms": list(ARM_IDS),
    }


def _failure(case_id: str, blind_id: str | None, failure_type: str, detail: Any) -> dict[str, Any]:
    return {
        "caseId": case_id,
        "blindId": blind_id,
        "failureType": failure_type,
        "detail": detail,
    }


def _validate_sender_result(result: Any) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(result, Mapping):
        return None, "sender_result_must_be_object"
    reply = result.get("reply")
    if not isinstance(reply, str) or not reply.strip():
        return None, "missing_or_invalid_reply"
    model = result.get("responseModel") or result.get("modelVersion")
    if not isinstance(model, str) or not model.strip():
        return None, "missing_response_model"
    usage = result.get("usage")
    if not isinstance(usage, Mapping):
        return None, "missing_usage"
    calls = usage.get("calls")
    if calls != 1:
        return None, "usage_calls_must_equal_one"
    input_tokens = usage.get("inputTokens")
    output_tokens = usage.get("outputTokens")
    for name, value in (("inputTokens", input_tokens), ("outputTokens", output_tokens)):
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            return None, f"missing_or_invalid_{name}"
    latency = result.get("latencyMs")
    if not isinstance(latency, (int, float)) or isinstance(latency, bool) or latency < 0:
        return None, "missing_or_invalid_latencyMs"
    cost = result.get("costUsd")
    if cost is not None and (
        not isinstance(cost, (int, float)) or isinstance(cost, bool) or cost < 0
    ):
        return None, "invalid_costUsd"
    normalized: dict[str, Any] = {
        "reply": reply,
        "responseModel": model,
        "usage": {
            "calls": 1,
            "inputTokens": int(input_tokens),
            "outputTokens": int(output_tokens),
        },
        "latencyMs": float(latency),
        "costUsd": float(cost) if cost is not None else None,
    }
    return normalized, None


def run_evaluation(
    *,
    sample_set_id: str = DEFAULT_SAMPLE_SET,
    run_head: str = "HEAD",
    enable_real_model: bool = False,
    allow_real_model_cost: bool = False,
    provider_profile: str = "",
    model: str = "",
    max_calls: int = 0,
    budget_usd: float = 0,
    statement: str = "",
    blind_seed: str = DEFAULT_BLIND_SEED,
    sender: Sender | None = None,
    rerun_of: Mapping[str, Any] | None = None,
    preflight_problems: Sequence[str] | None = None,
) -> dict[str, Any]:
    plan, assembled, cases = build_plan(
        sample_set_id=sample_set_id,
        run_head=run_head,
        blind_seed=blind_seed,
        provider_profile=provider_profile,
        model=model,
    )
    planned_calls = int(plan["budget"]["providerCallsPlanned"])
    problems = authorization_problems(
        enable_real_model=enable_real_model,
        allow_real_model_cost=allow_real_model_cost,
        provider_profile=provider_profile,
        model=model,
        max_calls=max_calls,
        budget_usd=budget_usd,
        statement=statement,
        planned_calls=planned_calls,
    )
    extra_problems = [str(item) for item in (preflight_problems or []) if str(item)]
    problems.extend(extra_problems)
    if sender is None and not extra_problems:
        problems.append("no live-model sender was provided")
    if not plan["runHead"]["resolved"]:
        problems.append(str(plan["runHead"].get("error")))
    if plan["failClosed"] and plan["failClosedReasons"]:
        problems.extend(
            reason for reason in plan["failClosedReasons"] if reason not in problems
        )
    rerun_info: dict[str, Any] | None = None
    if rerun_of is not None:
        previous = str(rerun_of.get("evaluationFingerprint") or "")
        current = str(plan["evaluationFingerprint"])
        if previous != current:
            problems.append(
                f"rerun evaluation fingerprint mismatch: previous={previous!r} current={current!r}"
            )
        else:
            rerun_info = {
                "evaluationFingerprint": previous,
                "previousStatus": rerun_of.get("status"),
                "previousMode": rerun_of.get("mode"),
                "previousRunHead": (rerun_of.get("runHead") or {}).get("head"),
            }
    plan["mode"] = "run"
    plan["runParameters"] = _run_parameters(
        sample_set_id=sample_set_id,
        run_head=run_head,
        provider_profile=provider_profile,
        model=model,
        max_calls=max_calls,
        budget_usd=budget_usd,
        statement=statement,
        blind_seed=blind_seed,
    )
    if rerun_info is not None:
        plan["rerunOf"] = rerun_info
    plan["provider"].update(
        {
            "profile": provider_profile or None,
            "requestedModel": model or None,
            "note": "NOT RUN" if problems else "authorized controlled run",
        }
    )
    plan["authorization"] = {
        "enableRealModel": bool(enable_real_model),
        "allowRealModelCost": bool(allow_real_model_cost),
        "providerProfile": provider_profile or None,
        "model": model or None,
        "maxCalls": max_calls,
        "budgetUsd": budget_usd,
        "authorizationStatement": statement or None,
        "authorized": not problems,
        "problems": list(problems),
    }
    plan["budget"].update({"maxCalls": max_calls, "budgetUsd": budget_usd})
    plan["failClosed"] = bool(problems)
    plan["failClosedReasons"] = list(problems)
    if problems:
        plan["status"] = "NOT RUN"
        plan["modelInvocation"] = {
            "status": "NOT RUN",
            "reason": "; ".join(problems),
            "failClosed": True,
            "callsPlanned": planned_calls,
            "callsMade": 0,
            "retries": 0,
        }
        plan["failures"].extend(
            {
                "caseId": "preflight",
                "failureType": "fail_closed",
                "detail": problem,
            }
            for problem in problems
        )
        plan["denominators"]["failed"] = max(
            int(plan["denominators"]["failed"]), len(plan["failures"])
        )
        return plan

    assert sender is not None
    blind_map = four_group.build_blind_mapping(
        [str(case["id"]) for case in cases], list(ARM_IDS), blind_seed
    )
    run_records: dict[str, dict[str, dict[str, Any]]] = {}
    scoring_records: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = list(plan["failures"])
    cases_report: list[dict[str, Any]] = []
    calls_made = 0
    input_tokens_total = 0
    output_tokens_total = 0
    spend_total = 0.0
    cost_complete = True
    response_models: set[str] = set()
    aborted = False
    abort_reason: str | None = None

    assembled_by_case = {row["caseId"]: row for row in assembled}
    case_by_id = {str(case["id"]): case for case in cases}
    for case in cases:
        case_id = str(case["id"])
        row = assembled_by_case[case_id]
        blind_runs: dict[str, dict[str, Any]] = {}
        case_calls = 0
        for arm_id in ARM_IDS:
            blind_id = blind_map[case_id][arm_id]
            if aborted:
                blind_runs[blind_id] = {
                    "blindId": blind_id,
                    "status": "NOT RUN",
                    "attempts": 0,
                    "retry": False,
                    "reason": abort_reason,
                }
                scoring_records.append(
                    {
                        "caseId": case_id,
                        "reply": "",
                        "source": "real_model",
                        "blindId": blind_id,
                    }
                )
                continue
            if calls_made + 1 > max_calls:
                aborted = True
                abort_reason = f"call limit reached: max_calls={max_calls}"
                failures.append(
                    _failure(case_id, blind_id, "call_limit_exceeded", abort_reason)
                )
                blind_runs[blind_id] = {
                    "blindId": blind_id,
                    "status": "NOT RUN",
                    "attempts": 0,
                    "retry": False,
                    "reason": abort_reason,
                }
                scoring_records.append(
                    {
                        "caseId": case_id,
                        "reply": "",
                        "source": "real_model",
                        "blindId": blind_id,
                    }
                )
                continue
            request_payload = {
                "caseId": case_id,
                "blindId": blind_id,
                "providerProfile": provider_profile,
                "model": model,
                "systemPrompt": row["arms"][arm_id]["request"]["systemPrompt"],
                "userPrompt": row["arms"][arm_id]["request"]["userPrompt"],
                "history": row["arms"][arm_id]["request"]["history"],
            }
            attempts = 1
            calls_made += 1
            case_calls += 1
            try:
                raw_result = sender(request_payload)
            except Exception as exc:  # noqa: BLE001 - sender failures stay auditable
                raw_result = None
                normalized, validation_error = None, (
                    f"sender_error:{type(exc).__name__}"
                )
            else:
                normalized, validation_error = _validate_sender_result(raw_result)
            if validation_error is not None or normalized is None:
                reason = validation_error or "invalid_sender_result"
                failures.append(
                    _failure(case_id, blind_id, reason, "no retry after invalid output")
                )
                blind_runs[blind_id] = {
                    "blindId": blind_id,
                    "status": "INVALID",
                    "attempts": attempts,
                    "retry": False,
                    "reason": reason,
                    "requestedModel": model,
                }
                scoring_records.append(
                    {
                        "caseId": case_id,
                        "reply": "",
                        "source": "real_model",
                        "blindId": blind_id,
                    }
                )
                aborted = True
                abort_reason = f"invalid model output: {reason}"
                continue
            assert normalized is not None
            response_model = normalized["responseModel"]
            response_models.add(response_model)
            usage = normalized["usage"]
            input_tokens_total += usage["inputTokens"]
            output_tokens_total += usage["outputTokens"]
            cost = normalized["costUsd"]
            if cost is None:
                cost_complete = False
                aborted = True
                abort_reason = (
                    "budget cannot be enforced: Provider did not report costUsd"
                )
                failures.append(
                    _failure(case_id, blind_id, "budget_cost_missing", abort_reason)
                )
            else:
                spend_total += cost
                if spend_total > float(budget_usd):
                    aborted = True
                    abort_reason = (
                        f"budget exceeded: spend {spend_total} > budget_usd={budget_usd}"
                    )
                    failures.append(
                        _failure(case_id, blind_id, "budget_exceeded", abort_reason)
                    )
            blind_runs[blind_id] = {
                "blindId": blind_id,
                "status": "RECEIVED",
                "attempts": attempts,
                "retry": False,
                "requestedModel": model,
                "responseModel": response_model,
                "usage": usage,
                "latencyMs": normalized["latencyMs"],
                "costUsd": cost,
                "replySha256": sha256_text(normalized["reply"]),
                "reason": abort_reason,
            }
            scoring_records.append(
                {
                    "caseId": case_id,
                    "reply": normalized["reply"],
                    "source": "real_model",
                    "blindId": blind_id,
                }
            )
        run_records[case_id] = blind_runs
        cases_report.append(
            {
                "caseId": case_id,
                "split": str(case_by_id[case_id].get("split")),
                "status": "NOT RUN"
                if all(item["status"] == "NOT RUN" for item in blind_runs.values())
                else "ATTEMPTED",
                "callsPlanned": len(ARM_IDS),
                "callsMade": case_calls,
                "runs": blind_runs,
                "blindScoring": {},
            }
        )

    if len(response_models) > 1:
        message = (
            "model version mismatch across calls: "
            + ", ".join(sorted(response_models))
        )
        plan["failClosed"] = True
        plan["failClosedReasons"].append(message)
        failures.append(
            {
                "caseId": "provider",
                "failureType": "model_version_mismatch",
                "detail": message,
            }
        )
    scoring_report = scorer.score_records(cases, scoring_records)
    score_by_key = {
        (row.get("caseId"), row.get("blindId")): row
        for row in scoring_report["results"]
        if row.get("blindId")
    }
    for case_row in cases_report:
        case_id = case_row["caseId"]
        for blind_id in case_row["runs"]:
            score_row = score_by_key.get((case_id, blind_id))
            if score_row is not None:
                case_row["blindScoring"][blind_id] = {
                    "blindId": blind_id,
                    "status": score_row.get("status"),
                    "dimensions": {
                        dimension: verdict.get("verdict")
                        for dimension, verdict in (score_row.get("dimensions") or {}).items()
                    },
                    "failureCategories": list(score_row.get("failureCategories") or []),
                    "requiresExternalReview": bool(
                        score_row.get("requiresExternalReview", False)
                    ),
                }
    completed_calls = sum(
        1
        for case_row in cases_report
        for arm in case_row["runs"].values()
        if arm["status"] == "RECEIVED"
    )
    invalid_calls = sum(
        1
        for case_row in cases_report
        for arm in case_row["runs"].values()
        if arm["status"] == "INVALID"
    )
    not_run_calls = sum(
        1
        for case_row in cases_report
        for arm in case_row["runs"].values()
        if arm["status"] == "NOT RUN"
    )
    summary = scoring_report["summary"]
    total_calls = planned_calls
    missing_calls = not_run_calls + invalid_calls
    within_budget = (
        cost_complete
        and spend_total <= float(budget_usd)
        and calls_made <= max_calls
    )
    if missing_calls > 0 and abort_reason:
        plan["failClosed"] = True
        if abort_reason not in plan["failClosedReasons"]:
            plan["failClosedReasons"].append(abort_reason)
    if not within_budget:
        plan["failClosed"] = True
        reason = f"budget/call limit exceeded: callsMade={calls_made} maxCalls={max_calls} spend={spend_total} budgetUsd={budget_usd}"
        if reason not in plan["failClosedReasons"]:
            plan["failClosedReasons"].append(reason)
    run_failed_closed = missing_calls > 0 or bool(plan["failClosed"])
    plan["status"] = "FAIL CLOSED" if run_failed_closed else "COMPLETED"
    plan["modelInvocation"] = {
        "status": "FAIL CLOSED" if run_failed_closed else "COMPLETED",
        "reason": abort_reason or (None if not run_failed_closed else "missing results"),
        "failClosed": run_failed_closed,
        "callsPlanned": total_calls,
        "callsMade": calls_made,
        "retries": 0,
    }
    plan["provider"].update(
        {
            "modelVersion": next(iter(response_models)) if len(response_models) == 1 else None,
            "responseModels": sorted(response_models),
            "note": "recorded response model from Provider payload",
        }
    )
    plan["budget"] = {
        "providerCallsAuthorized": max_calls,
        "providerCallsPlanned": total_calls,
        "providerCallsMade": calls_made,
        "maxCalls": max_calls,
        "budgetUsd": budget_usd,
        "inputTokens": input_tokens_total,
        "outputTokens": output_tokens_total,
        "estimatedSpendUsd": round(spend_total, 6) if cost_complete else None,
        "costComplete": cost_complete,
        "withinBudget": within_budget,
        "retries": 0,
        "autoRetry": False,
        "note": "报告型运行；不自动重试增加费用，不写入正式数据。",
    }
    plan["scoring"] = {
        "status": "SCORED" if completed_calls else "NOT RUN",
        "blindInput": {
            "groupFieldsRejected": True,
            "sealedMappingRead": False,
        },
        "recordsTotal": summary["recordsTotal"],
        "recordsScored": summary["recordsScored"],
        "missing": summary["missing"],
        "errors": summary["errors"],
        "notRun": summary["notRun"],
        "dimensionDenominator": summary["dimensionDenominator"],
        "dimensionValidN": summary["dimensionValidN"],
        "unknownCount": summary["unknownCount"],
        "notApplicableCount": summary["notApplicableCount"],
        "requiresExternalReviewCount": summary["requiresExternalReviewCount"],
        "failureCategoryCounts": summary["failureCategoryCounts"],
        "dimensionSummary": scoring_report["dimensionSummary"],
        "cases": [
            {
                "caseId": row.get("caseId"),
                "blindId": row.get("blindId"),
                "source": row.get("source"),
                "status": row.get("status"),
                "dimensions": {
                    dimension: verdict.get("verdict")
                    for dimension, verdict in (row.get("dimensions") or {}).items()
                },
                "failureCategories": list(row.get("failureCategories") or []),
                "requiresExternalReview": bool(row.get("requiresExternalReview", False)),
            }
            for row in scoring_report["results"]
        ],
        "evidenceNote": (
            "盲评只接收 blind-<n> 标签；密封映射不进入评分器输入或主报告。"
        ),
    }
    plan["denominators"] = {
        "sampleCases": len(cases),
        "arms": len(ARM_IDS),
        "plannedCalls": total_calls,
        "completedCalls": completed_calls,
        "invalidCalls": invalid_calls,
        "scoredRecords": summary["recordsScored"],
        "dimensionDenominator": summary["dimensionDenominator"],
        "missing": int(summary["missing"]),
        "failed": invalid_calls + int(summary["errors"]),
        "error": invalid_calls + int(summary["errors"]),
        "undetermined": summary["unknownCount"],
        "notRun": not_run_calls,
        "actualDenominator": summary["dimensionDenominator"],
    }
    plan["cases"] = cases_report
    plan["failures"] = failures
    plan["evidenceLevels"] = {
        "L1": {
            "status": "PASS",
            "note": "纯本地确定性检查：固定样本哈希、Legacy/Adaptive 输入装配与哈希、授权与预算预检。",
        },
        "L2": {
            "status": "PASS" if completed_calls else "NOT RUN",
            "note": "受控运行与盲评接线；不把合成夹具当作模型输出。",
        },
        "L3": {
            "status": "REPORTED" if completed_calls == total_calls and total_calls > 0 else "NOT RUN",
            "note": "真实模型结果报告型，不直接阻塞普通 CI；未以真实模型输出冒充学习收益。",
        },
        "L4": {
            "status": "NOT RUN",
            "note": "无真人学习者数据，不形成任何学习收益结论。",
        },
    }
    plan["boundary"] = (
        "真实模型结果仅用于受控 L3 教学行为报告，不进入普通 CI 门禁、"
        "不写入正式学习证据、不换算为 L4 真人学习收益。"
    )
    return plan


def write_unblinding_map(report: Mapping[str, Any], destination: Path | str) -> Path:
    path = Path(destination)
    blinding = report["blinding"]
    cases = report.get("sampleSet", {}).get("caseIds") or []
    mapping = four_group.build_blind_mapping(
        list(cases), list(ARM_IDS), str(blinding["seed"])
    )
    payload = {
        "schema": UNBLIND_SCHEMA,
        "evaluationFingerprint": report.get("evaluationFingerprint"),
        "seed": blinding["seed"],
        "algorithm": blinding["algorithm"],
        "assignmentDigest": four_group.blind_mapping_digest(mapping),
        "mapping": mapping,
        "note": "密封映射单独导出；主报告与评分器输入不读取本文件。",
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return path


def render_markdown(report: Mapping[str, Any]) -> str:
    provider = report["provider"]
    sample = report["sampleSet"]
    head = report["runHead"]
    budget = report["budget"]
    scoring = report["scoring"]
    denominators = report["denominators"]
    lines = [
        "# 受控真实模型教学评测报告（#1031）",
        "",
        f"- schema: `{report['schema']}`",
        f"- mode: `{report['mode']}`；status: `{report['status']}`",
        f"- evaluationFingerprint: `{report['evaluationFingerprint']}`",
        f"- providerProfile: `{provider.get('profile')}`；requestedModel: `{provider.get('requestedModel')}`",
        f"- responseModels: `{provider.get('responseModels')}`；modelVersion: `{provider.get('modelVersion')}`",
        f"- sampleSet: `{sample['id']}` split=`{sample['split']}` cases={sample['count']} contentSha256=`{sample['contentSha256']}`",
        f"- runHead: `{head.get('head')}` tree=`{head.get('tree')}` resolved={head.get('resolved')}",
        f"- inputs overallSha256: `{report['inputs']['overallSha256']}`",
        f"- authorization: authorized={report['authorization']['authorized']} maxCalls={budget['maxCalls']} budgetUsd={budget['budgetUsd']}",
        (
            f"- budget: planned={budget['providerCallsPlanned']} "
            f"made={budget['providerCallsMade']} inputTokens={budget['inputTokens']} "
            f"outputTokens={budget['outputTokens']} estimatedSpendUsd={budget['estimatedSpendUsd']} "
            f"costComplete={budget['costComplete']} withinBudget={budget['withinBudget']}"
        ),
        f"- modelInvocation: `{report['modelInvocation']['status']}` retries={report['modelInvocation']['retries']}",
        f"- blinding: digest=`{report['blinding']['assignmentDigest']}` unblindingIncluded={report['blinding']['unblindingIncluded']}",
        "",
        "## 四层证据状态",
        "",
        "| 层 | 状态 | 说明 |",
        "| --- | --- | --- |",
    ]
    for level, row in report["evidenceLevels"].items():
        lines.append(f"| {level} | {row['status']} | {row['note']} |")
    lines.extend(
        [
            "",
            "## 分母",
            "",
            f"- 固定样本：{denominators['sampleCases']}；臂数：{denominators['arms']}；计划调用：{denominators['plannedCalls']}",
            f"- 完成调用：{denominators['completedCalls']}；无效：{denominators.get('invalidCalls', 0)}；缺失：{denominators['missing']}；未运行：{denominators['notRun']}",
            f"- 盲评维度分母：{denominators['dimensionDenominator']}；无法判断：{denominators['undetermined']}；错误：{denominators['error']}",
            "",
            "## Legacy / Adaptive 输入与逐案例报告",
            "",
            "| 案例 | split | 计划调用 | 实际调用 | 状态 | 盲评状态 | 失败类型 |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for case in report["cases"]:
        blind_status = "; ".join(
            f"{blind_id}:{(case.get('blindScoring', {}).get(blind_id) or {}).get('status', 'NOT RUN')}"
            for blind_id in case.get("runs", {})
        )
        failure_types = sorted(
            {
                failure["failureType"]
                for failure in report["failures"]
                if failure.get("caseId") == case["caseId"]
            }
        )
        lines.append(
            f"| {case['caseId']} | {case['split']} | {case['callsPlanned']} | "
            f"{case['callsMade']} | {case['status']} | {blind_status or 'NOT RUN'} | "
            f"{', '.join(failure_types) or '无'} |"
        )
    lines.extend(
        [
            "",
            "## 盲评汇总",
            "",
            f"- status: `{scoring['status']}`；recordsTotal={scoring['recordsTotal']} "
            f"recordsScored={scoring['recordsScored']} dimensionDenominator={scoring['dimensionDenominator']}",
            f"- 盲化：groupFieldsRejected={scoring['blindInput']['groupFieldsRejected']} "
            f"sealedMappingRead={scoring['blindInput']['sealedMappingRead']}",
            "",
            "## 失败与拒绝报告",
            "",
        ]
    )
    if report["failures"]:
        lines.extend(
            [
                "| 案例 | 盲标签 | 失败类型 | 详情 |",
                "| --- | --- | --- | --- |",
            ]
        )
        for failure in report["failures"]:
            detail = json.dumps(failure.get("detail"), ensure_ascii=False)
            if len(detail) > 180:
                detail = detail[:177] + "..."
            lines.append(
                f"| {failure.get('caseId')} | {failure.get('blindId') or '-'} | "
                f"{failure.get('failureType')} | `{detail}` |"
            )
    else:
        lines.append("- 无失败。")
    lines.extend(
        [
            "",
            "## 边界与复跑",
            "",
            f"- {report['boundary']}",
            "- 默认 PR 不触发真实模型调用；本工作流只手动或定时运行，报告型不阻塞普通 CI。",
            "- 相同样本集、运行 HEAD、输入哈希、provider profile、模型与盲化种子得到同一 `evaluationFingerprint`，"
            "可用相同参数手动复跑并传入 `--rerun-of` 校验。",
            "- 密封映射默认不导出；仅显式 `--unblind-out` 写入独立文件，评分器与主报告不读取。",
            "",
            "```bash",
            "bash scripts/backend-python.sh ../scripts/ci/live-model-teaching-eval.py --out-dir backend/evals/out/live-model-teaching-eval",
            "bash scripts/verify.sh backend --test tests/test_live_model_teaching_eval.py",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def write_report(
    report: Mapping[str, Any],
    out_dir: Path | str,
    *,
    unblind_out: Path | str | None = None,
) -> tuple[Path, Path, Path | None]:
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / "report.json"
    markdown_path = directory / "report.md"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    markdown_path.write_text(render_markdown(report), encoding="utf-8")
    unblind_path = None
    if unblind_out is not None:
        unblind_path = write_unblinding_map(report, unblind_out)
    return json_path, markdown_path, unblind_path
