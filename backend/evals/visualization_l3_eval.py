"""Controlled L3 real-model visualization evaluation plan and runner (#1068).

Default invocation is a pure-local ``--plan``: 20 frozen stratified samples,
two arms (free inline SVG and constrained template family), 40 planned calls and
a 48-call retry-reserve ceiling. Any real call requires explicit authorization,
a provider profile, a positive USD budget, an authorization statement, a sender
and a call ceiling; otherwise the entry exits before any network request and
prints ``NOT RUN``. L3 model behaviour is never reported as L4 human learning.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import math
import os
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import interactive_explainer_service as explainer  # noqa: E402

SAMPLE_PATH = ROOT / "experiments" / "visualization-capability" / "frozen_sample.json"
DEFAULT_OUT_DIR = ROOT / "backend" / "evals" / "out" / "visualization-l3-eval"
SCHEMA = "zhifan.visualization-l3-eval.v1"
ISSUE = "#1068"
ARM_IDS = ("free_inline_svg", "constrained_template")
ARM_LABELS = {
    "free_inline_svg": "自由内联 SVG",
    "constrained_template": "约束模板族",
}
PLANNED_CALLS = 40
RETRY_RESERVE_RATIO = 0.2
MAX_CALLS = 48
ESTIMATED_INPUT_TOKENS = 72000
ESTIMATED_OUTPUT_TOKENS = 12000
MAGPIE_KEY_ENV = "MAGPIE_JUDGE_KEY"
MAGPIE_BASE_URL_ENV = "ZHIFAN_LIVE_EVAL_BASE_URL"
DEFAULT_MAGPIE_BASE_URL = "http://127.0.0.1:3425"
REQUIRED_AUTHORIZATION_FLAGS = (
    "--run",
    "--enable-real-model",
    "--allow-real-model-cost",
    "--provider-profile <id>",
    "--model <id>",
    "--max-calls <40..48>",
    "--budget-usd <positive>",
    "--statement '<who authorized this spend>'",
    "--sender <magpie|module:attr>",
)

EVIDENCE_LEVELS = {
    "L1": {
        "label": "确定性静态合同检查",
        "status": "NOT RUN",
        "denominator": 20,
        "missing": 0,
        "unknown": 0,
        "error": 0,
        "notRun": 20,
    },
    "L2": {
        "label": "合成夹具走真实解析入口",
        "status": "NOT RUN",
        "denominator": 20,
        "missing": 0,
        "unknown": 0,
        "error": 0,
        "notRun": 20,
    },
    "L3": {
        "label": "真实模型可视化行为（2 臂 × 20 样本）",
        "status": "NOT RUN",
        "denominator": PLANNED_CALLS,
        "missing": PLANNED_CALLS,
        "unknown": 0,
        "error": 0,
        "notRun": PLANNED_CALLS,
    },
    "L4": {
        "label": "真人学习效果（不从 L3 推断）",
        "status": "NOT RUN",
        "denominator": 20,
        "missing": 0,
        "unknown": 0,
        "error": 0,
        "notRun": 20,
    },
}


def _digest(samples: Sequence[Mapping[str, Any]]) -> str:
    return hashlib.sha256(
        json.dumps(list(samples), ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def load_frozen_sample() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not SAMPLE_PATH.is_file():
        raise ValueError(f"frozen sample not found: {SAMPLE_PATH}")
    payload = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
    samples = payload.get("samples")
    if not isinstance(samples, list) or len(samples) != 20:
        raise ValueError("frozen sample must contain exactly 20 samples")
    digest = _digest(samples)
    if payload.get("sha256") != digest:
        raise ValueError("frozen sample sha256 mismatch")
    layers: dict[str, int] = {}
    for sample in samples:
        layer = str(sample.get("layer") or "")
        layers[layer] = layers.get(layer, 0) + 1
    meta = {
        "path": str(SAMPLE_PATH.relative_to(ROOT)),
        "sampleCount": len(samples),
        "sha256": digest,
        "layers": layers,
        "schema": payload.get("schema"),
        "frozenAt": payload.get("frozenAt"),
    }
    return samples, meta


def _prompt_for(sample: Mapping[str, Any], arm: str) -> dict[str, Any]:
    title = str(sample.get("title") or "")
    layer = str(sample.get("layer") or "")
    intent = str(sample.get("expectedLearningIntent") or "")
    if arm == "free_inline_svg":
        arm_rule = (
            "返回单个自包含静态内联 SVG（svg 字段），不要脚本、外链、事件属性或外部样式；"
            "必须同时返回顶层 visualization 计划与 textAlternative。"
        )
    else:
        arm_rule = (
            "使用受约束的声明式载荷（受支持 demo 或通用 scene），不要返回自由 SVG；"
            "必须同时返回顶层 visualization 计划与 textAlternative。"
        )
    system_prompt = (
        "你是知返的可视化评测答题模型。只输出 JSON，字段为 title、summaryMarkdown、"
        "textAlternative、complexity、steps、visualization，以及所选形态载荷。"
        "不要编造资料页码，不要把学习效果写成结论。"
    )
    user_prompt = (
        f"章节标题：{title}\n表达分层：{layer}\n学习意图：{intent}\n"
        f"评测臂：{arm}\n要求：{arm_rule}"
    )
    return {"systemPrompt": system_prompt, "userPrompt": user_prompt}


def build_plan() -> dict[str, Any]:
    samples, meta = load_frozen_sample()
    arms = [
        {"id": arm, "label": ARM_LABELS[arm], "callsPerSample": 1, "samples": len(samples)}
        for arm in ARM_IDS
    ]
    planned_calls = len(samples) * len(ARM_IDS)
    max_calls = planned_calls + math.ceil(planned_calls * RETRY_RESERVE_RATIO)
    plan = {
        "schema": SCHEMA,
        "issue": ISSUE,
        "mode": "plan",
        "status": "NOT RUN",
        "failClosed": False,
        "failClosedReasons": [],
        "sampleSet": meta,
        "arms": arms,
        "plannedCalls": planned_calls,
        "maxCalls": max_calls,
        "retryReserve": {
            "ratio": RETRY_RESERVE_RATIO,
            "calls": max_calls - planned_calls,
        },
        "fullPlan": {
            "arms": [
                *arms,
                {"id": "openui_graphic", "callsPerSample": 1, "samples": len(samples)},
            ],
            "plannedCalls": planned_calls + len(samples),
            "maxCalls": planned_calls + len(samples)
            + math.ceil((planned_calls + len(samples)) * RETRY_RESERVE_RATIO),
        },
        "budget": {
            "budgetUsd": None,
            "budgetStatus": "NOT SET — requires explicit user authorization",
            "estimatedInputTokens": ESTIMATED_INPUT_TOKENS,
            "estimatedOutputTokens": ESTIMATED_OUTPUT_TOKENS,
            "estimationMethod": "local chars/4 estimate, not provider tokenizer",
            "costEstimateUsd": None,
        },
        "provider": {
            "profile": None,
            "requestedModel": None,
            "note": "NOT RUN：未配置真实 Provider；计划不发起任何请求。",
        },
        "authorization": {
            "enableRealModel": False,
            "allowRealModelCost": False,
            "providerProfile": None,
            "model": None,
            "maxCalls": 0,
            "budgetUsd": 0,
            "authorizationStatement": None,
            "sender": None,
            "authorized": False,
            "problems": ["plan only: real model execution is not enabled"],
        },
        "modelInvocation": {
            "status": "NOT RUN",
            "reason": "plan only; no Provider call",
            "callsPlanned": planned_calls,
            "callsMade": 0,
            "retries": 0,
        },
        "denominators": {
            "sampleCases": len(samples),
            "arms": len(ARM_IDS),
            "plannedCalls": planned_calls,
            "attemptedCalls": 0,
            "completedCalls": 0,
            "failedCalls": 0,
            "missing": 0,
            "unknown": 0,
            "error": 0,
            "notRun": planned_calls,
        },
        "evidenceLevels": json.loads(json.dumps(EVIDENCE_LEVELS)),
        "cases": [],
        "failures": [],
        "requiredAuthorizationFlags": list(REQUIRED_AUTHORIZATION_FLAGS),
        "boundary": (
            "L3 只评估真实模型可视化行为；L4 真人学习效果保持 NOT RUN，"
            "不从 L3 结果推断学习收益。"
        ),
    }
    return plan


def authorization_problems(
    *,
    enable_real_model: bool,
    allow_real_model_cost: bool,
    provider_profile: str,
    model: str,
    max_calls: Any,
    budget_usd: Any,
    statement: str,
    sender: Any,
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
    else:
        if max_calls < PLANNED_CALLS:
            problems.append(f"planned calls {PLANNED_CALLS} exceed max_calls={max_calls}")
        if max_calls > MAX_CALLS:
            problems.append(f"max_calls {max_calls} exceeds retry ceiling {MAX_CALLS}")
    if (
        not isinstance(budget_usd, (int, float))
        or isinstance(budget_usd, bool)
        or float(budget_usd) <= 0
    ):
        problems.append("budget_usd must be a positive number")
    if not str(statement or "").strip():
        problems.append("authorization statement must record who approved the spend")
    if sender is None:
        problems.append("no live-model sender was provided")
    return problems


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
    if usage.get("calls") != 1:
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
    if not isinstance(cost, (int, float)) or isinstance(cost, bool) or cost < 0:
        return None, "missing_or_invalid_costUsd"
    return {
        "reply": reply,
        "responseModel": model,
        "usage": {
            "calls": 1,
            "inputTokens": int(input_tokens),
            "outputTokens": int(output_tokens),
        },
        "latencyMs": float(latency),
        "costUsd": float(cost),
    }, None


def _parse_reply(reply: str) -> tuple[dict[str, Any] | None, str | None]:
    try:
        parsed = explainer._parse_model_response(reply)
    except explainer.ExplainerError as exc:
        return None, f"protocol:{exc.code}"
    except Exception as exc:  # noqa: BLE001 - eval records malformed model output
        return None, f"parse_error:{type(exc).__name__}"
    return {
        "demoShape": parsed.get("demoShape"),
        "demoFallbackReason": parsed.get("demoFallbackReason"),
        "fallbackComplete": parsed.get("fallbackComplete"),
        "fallbackRecall": parsed.get("fallbackRecall"),
        "fallbackMissingConcepts": parsed.get("fallbackMissingConcepts"),
        "textAlternativePresent": parsed.get("textAlternative") is not None,
        "visualizationNeeded": (
            parsed.get("visualization") or {}
        ).get("needed") if isinstance(parsed.get("visualization"), Mapping) else None,
    }, None


def deterministic_baseline(samples: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    l1_failures: list[dict[str, Any]] = []
    if len(samples) != 20:
        l1_failures.append({"check": "sample_count", "detail": len(samples)})
    l2_errors: list[dict[str, Any]] = []
    for sample in samples:
        candidate = sample.get("candidateResponse")
        if not isinstance(candidate, Mapping):
            l2_errors.append({"sampleId": sample.get("id"), "error": "missing_candidate"})
            continue
        parsed, error = _parse_reply(json.dumps(candidate, ensure_ascii=False))
        if error is not None or parsed is None:
            l2_errors.append({"sampleId": sample.get("id"), "error": error})
    return {
        "L1": {
            "status": "PASS" if not l1_failures else "FAIL",
            "denominator": 20,
            "missing": 0,
            "unknown": 0,
            "error": len(l1_failures),
            "notRun": 0,
            "failures": l1_failures,
        },
        "L2": {
            "status": "PASS" if not l2_errors else "FAIL",
            "denominator": len(samples),
            "missing": 0,
            "unknown": 0,
            "error": len(l2_errors),
            "notRun": 0,
            "errors": l2_errors,
        },
    }


def run_evaluation(
    *,
    enable_real_model: bool = False,
    allow_real_model_cost: bool = False,
    provider_profile: str = "",
    model: str = "",
    max_calls: int = 0,
    budget_usd: float = 0,
    statement: str = "",
    sender: Any = None,
    preflight_problems: Sequence[str] | None = None,
) -> dict[str, Any]:
    plan = build_plan()
    samples, _meta = load_frozen_sample()
    plan["mode"] = "run"
    problems = authorization_problems(
        enable_real_model=enable_real_model,
        allow_real_model_cost=allow_real_model_cost,
        provider_profile=provider_profile,
        model=model,
        max_calls=max_calls,
        budget_usd=budget_usd,
        statement=statement,
        sender=sender,
    )
    problems.extend(str(item) for item in (preflight_problems or []) if str(item))
    plan["authorization"] = {
        "enableRealModel": bool(enable_real_model),
        "allowRealModelCost": bool(allow_real_model_cost),
        "providerProfile": provider_profile or None,
        "model": model or None,
        "maxCalls": max_calls,
        "budgetUsd": budget_usd,
        "authorizationStatement": statement or None,
        "sender": getattr(sender, "__name__", None) if sender is not None else None,
        "authorized": False,
        "problems": list(problems),
    }
    plan["budget"].update({"budgetUsd": budget_usd if budget_usd else None, "maxCalls": max_calls})
    baseline = deterministic_baseline(samples)
    plan["evidenceLevels"]["L1"] = baseline["L1"]
    plan["evidenceLevels"]["L2"] = baseline["L2"]
    if problems:
        plan["status"] = "NOT RUN"
        plan["failClosed"] = True
        plan["failClosedReasons"] = list(problems)
        plan["evidenceLevels"]["L3"] = {
            **EVIDENCE_LEVELS["L3"],
            "missing": PLANNED_CALLS,
            "notRun": PLANNED_CALLS,
            "reason": "; ".join(problems),
        }
        plan["modelInvocation"] = {
            "status": "NOT RUN",
            "reason": "; ".join(problems),
            "callsPlanned": PLANNED_CALLS,
            "callsMade": 0,
            "retries": 0,
        }
        plan["failures"].extend(
            {"caseId": "preflight", "failureType": "fail_closed", "detail": problem}
            for problem in problems
        )
        plan["denominators"].update(
            {"missing": PLANNED_CALLS, "notRun": PLANNED_CALLS, "error": 0}
        )
        return plan
    assert sender is not None
    plan["authorization"]["authorized"] = True
    plan["budget"]["budgetStatus"] = "AUTHORIZED"
    plan["provider"].update(
        {"profile": provider_profile, "requestedModel": model, "note": "authorized controlled run"}
    )
    cases: list[dict[str, Any]] = []
    for sample in samples:
        for arm in ARM_IDS:
            cases.append(
                {
                    "caseId": f"{sample['id']}:{arm}",
                    "sampleId": sample["id"],
                    "layer": sample.get("layer"),
                    "arm": arm,
                    "status": "NOT RUN",
                    "attempts": 0,
                    "callsMade": 0,
                    "failureType": None,
                    "detail": None,
                    "result": None,
                }
            )
    calls_made = 0
    retries_used = 0
    cost_spent = 0.0
    response_models: list[str] = []
    failures: list[dict[str, Any]] = []
    stopped_reason: str | None = None

    def call_case(case: dict[str, Any], sample: Mapping[str, Any]) -> bool:
        nonlocal calls_made, cost_spent, stopped_reason
        if calls_made >= max_calls:
            stopped_reason = f"max_calls={max_calls} reached"
            return False
        if cost_spent >= float(budget_usd):
            stopped_reason = f"budget_usd={budget_usd} exhausted"
            return False
        request = {
            "model": model,
            **_prompt_for(sample, str(case["arm"])),
            "sampleId": sample.get("id"),
            "arm": case["arm"],
        }
        started = time.monotonic()
        try:
            raw_result = sender(request)
        except Exception as exc:  # noqa: BLE001 - eval records sender failure
            raw_result = None
            validation_error = f"sender_error:{type(exc).__name__}"
        else:
            validation_error = None
        elapsed_ms = round((time.monotonic() - started) * 1000, 2)
        calls_made += 1
        case["attempts"] = int(case["attempts"]) + 1
        case["callsMade"] = int(case["callsMade"]) + 1
        if raw_result is not None:
            normalized, error = _validate_sender_result(raw_result)
            validation_error = validation_error or error
        else:
            normalized = None
        if validation_error is not None or normalized is None:
            case["status"] = "error"
            case["failureType"] = validation_error or "invalid_sender_result"
            case["detail"] = validation_error
            return True
        cost_spent += float(normalized["costUsd"])
        response_models.append(str(normalized["responseModel"]))
        if cost_spent > float(budget_usd):
            stopped_reason = f"budget_usd={budget_usd} exceeded"
            case["status"] = "error"
            case["failureType"] = "budget_exceeded"
            case["detail"] = f"spent={round(cost_spent, 6)}"
            case["result"] = {
                "responseModel": normalized["responseModel"],
                "usage": normalized["usage"],
                "latencyMs": normalized["latencyMs"],
                "costUsd": normalized["costUsd"],
            }
            return False
        parsed, parse_error = _parse_reply(str(normalized["reply"]))
        case["result"] = {
            **(parsed if parsed else {}),
            "responseModel": normalized["responseModel"],
            "usage": normalized["usage"],
            "latencyMs": normalized["latencyMs"],
            "clientElapsedMs": elapsed_ms,
            "costUsd": normalized["costUsd"],
        }
        if parse_error is not None or parsed is None:
            case["status"] = "error"
            case["failureType"] = parse_error or "parse_failed"
            case["detail"] = parse_error
            return True
        case["status"] = "completed"
        case["failureType"] = None
        case["detail"] = None
        return True

    by_id = {str(sample["id"]): sample for sample in samples}
    for case in cases:
        if not call_case(case, by_id[str(case["sampleId"])]):
            break
    failed = [case for case in cases if case["status"] == "error"]
    for case in failed:
        if stopped_reason:
            break
        if calls_made >= max_calls:
            stopped_reason = f"max_calls={max_calls} reached"
            break
        retries_used += 1
        call_case(case, by_id[str(case["sampleId"])])
    attempted = [case for case in cases if case["callsMade"] > 0]
    completed = [case for case in cases if case["status"] == "completed"]
    errors = [case for case in cases if case["status"] == "error"]
    not_run_cases = [case for case in cases if case["callsMade"] == 0]
    unknown = [
        case for case in completed
        if not (case.get("result") or {}).get("fallbackComplete")
    ]
    failures.extend(
        {
            "caseId": case["caseId"],
            "failureType": case["failureType"],
            "detail": case["detail"],
        }
        for case in errors
    )
    plan["cases"] = cases
    plan["failures"] = failures
    plan["status"] = "COMPLETED" if not errors and not not_run_cases else "PARTIAL"
    if stopped_reason:
        plan["status"] = "PARTIAL"
        plan["failClosed"] = True
        plan["failClosedReasons"].append(stopped_reason)
    plan["provider"].update(
        {
            "modelVersion": response_models[0] if response_models else None,
            "responseModels": sorted(set(response_models)),
        }
    )
    plan["budget"].update(
        {
            "callsMade": calls_made,
            "retries": retries_used,
            "costSpentUsd": round(cost_spent, 6),
            "withinBudget": cost_spent <= float(budget_usd),
        }
    )
    plan["modelInvocation"] = {
        "status": "COMPLETED" if plan["status"] == "COMPLETED" else "PARTIAL",
        "callsPlanned": PLANNED_CALLS,
        "callsMade": calls_made,
        "retries": retries_used,
        "stoppedReason": stopped_reason,
    }
    plan["denominators"].update(
        {
            "attemptedCalls": len(attempted),
            "completedCalls": len(completed),
            "failedCalls": len(errors),
            "missing": len(not_run_cases),
            "unknown": len(unknown),
            "error": len(errors),
            "notRun": len(not_run_cases),
        }
    )
    plan["evidenceLevels"]["L3"] = {
        "label": EVIDENCE_LEVELS["L3"]["label"],
        "status": plan["modelInvocation"]["status"],
        "denominator": len(cases),
        "missing": len(not_run_cases),
        "unknown": len(unknown),
        "error": len(errors),
        "notRun": len(not_run_cases),
    }
    return plan


def render_markdown(report: Mapping[str, Any]) -> str:
    lines = [
        "# 可视化 L3 真实模型评测报告（#1068）",
        "",
        f"- 状态：`{report['status']}`",
        f"- 证据分层：L1 静态合同 / L2 合成夹具 / L3 真实模型可视化 / L4 真人学习效果（不从 L3 推断）",
        f"- 冻结样本：{report['sampleSet']['sampleCount']} 条，sha256 `{report['sampleSet']['sha256']}`",
        f"- 调用计划：planned={report['plannedCalls']} max={report['maxCalls']} "
        f"made={report['modelInvocation']['callsMade']} retries={report['modelInvocation']['retries']}",
        f"- 预算：budgetUsd={report['budget'].get('budgetUsd')} "
        f"spentUsd={report['budget'].get('costSpentUsd', 0)}",
        "",
        "| 层级 | 状态 | 分母 | missing | unknown | error | NOT RUN |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for level in ("L1", "L2", "L3", "L4"):
        row = report["evidenceLevels"][level]
        lines.append(
            f"| {level} | {row.get('status')} | {row.get('denominator')} | "
            f"{row.get('missing', 0)} | {row.get('unknown', 0)} | "
            f"{row.get('error', 0)} | {row.get('notRun', 0)} |"
        )
    lines.extend(
        [
            "",
            "L3 只说明真实模型输出是否满足可视化合同与文本替代门槛，不等于 L4 学习收益；"
            "真实调用必须由用户显式提供 Provider profile、USD 预算、授权声明与 sender。",
        ]
    )
    return "\n".join(lines) + "\n"


def _write_report(report: Mapping[str, Any], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / "report.json"
    markdown_path = out_dir / "report.md"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    markdown_path.write_text(render_markdown(report), encoding="utf-8")
    return report_path


def _magpie_sender(request: Mapping[str, Any]) -> Mapping[str, Any]:
    import httpx

    api_key = os.environ.get(MAGPIE_KEY_ENV, "")
    if not api_key:
        raise RuntimeError(f"missing credential env {MAGPIE_KEY_ENV}")
    base_url = os.environ.get(MAGPIE_BASE_URL_ENV, DEFAULT_MAGPIE_BASE_URL)
    started = time.monotonic()
    with httpx.Client(
        base_url=base_url,
        trust_env=False,
        timeout=60,
        headers={"Authorization": "Bearer " + api_key},
    ) as client:
        response = client.post(
            "/v1/chat/completions",
            json={
                "model": request["model"],
                "max_tokens": 2000,
                "stream": False,
                "messages": [
                    {"role": "system", "content": request["systemPrompt"]},
                    {"role": "user", "content": request["userPrompt"]},
                ],
            },
        )
        response.raise_for_status()
        body = response.json()
    latency_ms = round((time.monotonic() - started) * 1000, 2)
    choices = body.get("choices") or []
    choice = choices[0] if choices else {}
    content = (choice.get("message") or {}).get("content") or ""
    if choice.get("finish_reason") not in (None, "stop"):
        content = ""
    usage = body.get("usage") or {}
    cost = usage.get("costUsd", usage.get("cost"))
    return {
        "reply": content,
        "responseModel": body.get("model", request["model"]),
        "usage": {
            "calls": 1,
            "inputTokens": usage.get("prompt_tokens", usage.get("input_tokens", 0)),
            "outputTokens": usage.get("completion_tokens", usage.get("output_tokens", 0)),
        },
        "latencyMs": latency_ms,
        "costUsd": cost,
    }


def load_sender(spec: str) -> tuple[Any | None, str | None]:
    if not spec:
        return None, "sender is empty"
    if spec == "magpie":
        if not os.environ.get(MAGPIE_KEY_ENV):
            return None, f"missing credential env {MAGPIE_KEY_ENV}"
        return _magpie_sender, None
    if ":" not in spec:
        return None, f"unsupported --sender {spec!r}; use 'magpie' or module:attribute"
    module_name, _, attribute = spec.partition(":")
    if not module_name or not attribute:
        return None, f"--sender must look like module:attribute, got {spec!r}"
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:  # noqa: BLE001 - fail closed sender config
        return None, f"cannot import sender module {module_name!r}: {type(exc).__name__}"
    sender = getattr(module, attribute, None)
    if sender is None:
        return None, f"sender target not found: {spec}"
    return sender, None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--enable-real-model", action="store_true")
    parser.add_argument("--allow-real-model-cost", action="store_true")
    parser.add_argument("--provider-profile", default="")
    parser.add_argument("--model", default="")
    parser.add_argument("--max-calls", type=int, default=0)
    parser.add_argument("--budget-usd", type=float, default=0.0)
    parser.add_argument("--statement", default="")
    parser.add_argument("--sender", default="")
    args = parser.parse_args(argv)
    if not args.run:
        plan = build_plan()
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "plan.json").write_text(
            json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0
    preflight: list[str] = []
    sender = None
    if args.sender:
        sender, sender_error = load_sender(args.sender)
        if sender_error:
            preflight.append(sender_error)
    else:
        preflight.append("sender is empty")
    report = run_evaluation(
        enable_real_model=args.enable_real_model,
        allow_real_model_cost=args.allow_real_model_cost,
        provider_profile=args.provider_profile,
        model=args.model,
        max_calls=args.max_calls,
        budget_usd=args.budget_usd,
        statement=args.statement,
        sender=sender,
        preflight_problems=preflight,
    )
    report_path = _write_report(report, Path(args.out_dir))
    if report["status"] == "NOT RUN":
        print(f"NOT RUN: {'; '.join(report.get('failClosedReasons') or [])}")
        print(f"report: {report_path}")
        return 2
    print(
        f"visualization_l3_eval status={report['status']} "
        f"callsMade={report['modelInvocation']['callsMade']} "
        f"retries={report['modelInvocation']['retries']} "
        f"spentUsd={report['budget'].get('costSpentUsd', 0)}"
    )
    print(f"report: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
