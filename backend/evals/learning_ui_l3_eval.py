"""Controlled L3 real-model evaluation for Learning UI expression selection (#1178).

Default invocation is a pure-local ``--plan``: eight frozen samples, four arms
(current contract prompt vs explicit capability list crossed with no selection
Skill vs mounted selection Skill), 32 planned calls and a 39-call retry-reserve
ceiling. Any real call requires explicit authorization, a provider profile, a
positive USD budget, an authorization statement, a sender and a call ceiling;
otherwise the entry exits before any network request and prints ``NOT RUN``.
Preflight failures and malformed harness inputs are recorded separately and stay
out of the formal denominator. Missing provider cost remains ``UNKNOWN``. L3 is
real-model behavior only; L4 human learning outcomes are never part of the L3
denominator and are never inferred from L3.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import math
import os
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import (  # noqa: E402
    explainer_demo_contract,
    explainer_fallback,
    explainer_visualization_plan,
    learning_ui_contract as contract,
    learning_ui_renderer as renderer,
    learning_ui_renderer_text as renderer_text,
    learning_ui_selection as selection,
    learning_ui_selection_skill as selection_skill,
)
from app.services.learning_workspace_projection import PROJECTION_VERSION  # noqa: E402
from app.services.visual_capability_routing import (  # noqa: E402
    DEFAULT_REGISTRY,
    REGISTRY_VERSION,
    capability_by_id,
)

SCHEMA = "zhifan.learning-ui-l3-eval.v1"
SAMPLE_SCHEMA = "learning_ui_l3_sample_v1"
ISSUE = "#1178"
ROOT_DIR = ROOT
SAMPLE_PATH = ROOT / "backend" / "evals" / "fixtures" / "learning_ui_l3" / "samples.json"
DEFAULT_OUT_DIR = ROOT / "backend" / "evals" / "out" / "learning-ui-l3-eval"

ARM_SPECS: tuple[dict[str, Any], ...] = (
    {
        "id": "contract_no_skill",
        "label": "当前合同提示 · 无 Learning UI 选择 Skill",
        "promptVariant": "current_contract",
        "skillMounted": False,
    },
    {
        "id": "contract_with_skill",
        "label": "当前合同提示 · 挂载 Learning UI 选择 Skill",
        "promptVariant": "current_contract",
        "skillMounted": True,
    },
    {
        "id": "capability_list_no_skill",
        "label": "显式能力清单 · 无 Learning UI 选择 Skill",
        "promptVariant": "explicit_capability_list",
        "skillMounted": False,
    },
    {
        "id": "capability_list_with_skill",
        "label": "显式能力清单 · 挂载 Learning UI 选择 Skill",
        "promptVariant": "explicit_capability_list",
        "skillMounted": True,
    },
)
ARM_IDS = tuple(arm["id"] for arm in ARM_SPECS)
ARM_BY_ID = {arm["id"]: arm for arm in ARM_SPECS}
PROMPT_VARIANTS = ("current_contract", "explicit_capability_list")

RETRY_RESERVE_RATIO = 0.2
ESTIMATED_INPUT_TOKENS = 48000
ESTIMATED_OUTPUT_TOKENS = 8000
MAGPIE_KEY_ENV = "MAGPIE_JUDGE_KEY"
MAGPIE_BASE_URL_ENV = "ZHIFAN_LIVE_EVAL_BASE_URL"
DEFAULT_MAGPIE_BASE_URL = "http://127.0.0.1:3425"
REQUIRED_AUTHORIZATION_FLAGS = (
    "--run",
    "--enable-real-model",
    "--allow-real-model-cost",
    "--provider-profile <id>",
    "--model <id>",
    "--max-calls <planned..ceiling>",
    "--budget-usd <positive>",
    "--statement '<who authorized this spend>'",
    "--sender <magpie|module:attr>",
)
REQUIRED_REPLY_KEYS = (
    "intent",
    "capabilityId",
    "renderer",
    "summaryMarkdown",
    "steps",
    "textAlternative",
    "visualization",
    "selectionReason",
)
CRITERIA = (
    "capabilitySelection",
    "contractValidity",
    "rendererSuccess",
    "fallbackQuality",
    "traceCompleteness",
)
FAILURE_CATEGORIES = (
    "preflight_failed",
    "malformed_harness",
    "sender_error",
    "invalid_sender_result",
    "invalid_reply_json",
    "reply_not_object",
    "budget_exceeded",
    "max_calls_reached",
    "unregistered_capability",
    "capability_mismatch",
    "contract_invalid",
    "renderer_failed",
    "fallback_incomplete",
    "trace_incomplete",
    "unknown_failure",
)
TRACE_REQUIRED_KEYS = (
    "traceVersion",
    "activityId",
    "artifactId",
    "contractRevision",
    "stateRevision",
    "fault",
    "renderer",
    "mount",
    "capabilityId",
    "rendererChain",
    "mountChain",
    "fallbackChain",
    "reasonCodes",
    "objectiveId",
    "sourceRevisionIds",
    "intent",
    "selectedCapability",
    "selectionReason",
    "activityEffect",
    "masteryClaim",
)
EVIDENCE_LABELS = {
    "L1": "确定性静态合同检查",
    "L2": "合成夹具/受控回放（合成夹具不是模型输出）",
    "L3": "真实模型 Learning UI 行为（4 臂 × 冻结样本）",
    "L4": "真人学习效果（不从 L3 推断，不进入 L3 分母）",
}


def _digest_samples(samples: Sequence[Mapping[str, Any]]) -> str:
    return hashlib.sha256(
        json.dumps(list(samples), ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _meta(samples: Sequence[Mapping[str, Any]], path_label: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
    layers: dict[str, int] = {}
    intents: dict[str, int] = {}
    for sample in samples:
        layer = str(sample.get("layer") or "")
        layers[layer] = layers.get(layer, 0) + 1
        intent = str(sample.get("intent") or "")
        intents[intent] = intents.get(intent, 0) + 1
    return {
        "path": path_label,
        "sampleCount": len(samples),
        "sha256": _digest_samples(samples),
        "schema": (payload or {}).get("schema", SAMPLE_SCHEMA),
        "frozenAt": (payload or {}).get("frozenAt"),
        "layers": layers,
        "intents": intents,
    }


def load_frozen_samples() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not SAMPLE_PATH.is_file():
        raise ValueError(f"frozen sample not found: {SAMPLE_PATH}")
    payload = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
    samples = payload.get("samples")
    if not isinstance(samples, list) or len(samples) != 8:
        raise ValueError("frozen sample must contain exactly 8 samples")
    if payload.get("schema") != SAMPLE_SCHEMA:
        raise ValueError(f"frozen sample schema must be {SAMPLE_SCHEMA!r}")
    digest = _digest_samples(samples)
    if payload.get("sha256") != digest:
        raise ValueError("frozen sample sha256 mismatch")
    return [dict(sample) for sample in samples], _meta(
        samples, str(SAMPLE_PATH.relative_to(ROOT)), payload
    )


def validate_sample(sample: Any) -> list[str]:
    problems: list[str] = []
    if not isinstance(sample, Mapping):
        return ["sample must be an object"]
    for field in (
        "id",
        "title",
        "layer",
        "intent",
        "workspaceId",
        "objectiveId",
        "activityId",
        "activityKind",
        "artifactId",
        "sourceDocumentId",
        "sourceLearningUnitId",
        "sourceRevisionId",
    ):
        value = sample.get(field)
        if not isinstance(value, str) or not value.strip():
            problems.append(f"{field} must be a non-empty string")
    intent = sample.get("intent")
    if isinstance(intent, str) and intent not in selection.SELECTION_INTENTS:
        problems.append(f"unknown intent: {intent}")
    for field in ("workspaceRevision", "artifactRevision"):
        value = sample.get(field)
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            problems.append(f"{field} must be a positive integer")
    concepts = sample.get("requiredConcepts")
    if (
        not isinstance(concepts, list)
        or not concepts
        or any(not isinstance(item, str) or not item.strip() for item in concepts)
    ):
        problems.append("requiredConcepts must be a non-empty string list")
    return problems


def _sample_projection(sample: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "projectionVersion": PROJECTION_VERSION,
        "readOnly": True,
        "stamp": f"sha256:eval-{sample['id']}",
        "workspace": {
            "id": sample["workspaceId"],
            "revision": sample["workspaceRevision"],
            "identity": {
                "id": sample["workspaceId"],
                "revision": sample["workspaceRevision"],
            },
            "objectiveVersionId": sample["objectiveId"],
        },
        "objective": {
            "objectiveVersionId": sample["objectiveId"],
            "available": True,
            "contentText": sample["title"],
            "actionText": "解释学习内容",
            "basis": "objective_version",
        },
        "activities": [
            {
                "activityId": sample["activityId"],
                "title": sample["title"],
                "activityKind": sample["activityKind"],
                "activityType": "concept_explanation",
                "status": "active",
            }
        ],
        "sources": [{"contentRevisionId": sample["sourceRevisionId"]}],
    }


def expected_selection(sample: Mapping[str, Any]) -> dict[str, Any]:
    record = selection.select_learning_ui(
        _sample_projection(sample),
        str(sample["intent"]),
        activity_id=str(sample["activityId"]),
    )
    return {
        "capabilityId": record.selected_capability,
        "renderer": record.renderer,
        "need": record.need,
        "fallbackChain": list(record.fallback_chain),
        "unmetRequirements": list(record.unmet_requirements),
        "reasonCodes": list(record.reason_codes),
    }


def capability_catalog() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for capability in sorted(DEFAULT_REGISTRY, key=lambda item: item.id):
        rows.append(
            {
                "id": capability.id,
                "family": capability.family,
                "needs": list(capability.needs),
                "interaction": capability.interaction,
                "computeOwner": capability.compute_owner,
                "renderer": renderer.renderer_for_capability(capability.id),
                "fallbackIds": list(capability.fallback_ids),
            }
        )
    return rows


def _current_contract_prompt() -> str:
    return (
        "【当前合同提示（取自 explainer_visualization_plan.VISUALIZATION_PROMPT）】\n"
        + explainer_visualization_plan.VISUALIZATION_PROMPT
        + "\n"
        + explainer_demo_contract.DEMO_CONTRACT_PROMPT
    )


def _explicit_capability_list_prompt() -> str:
    lines = [
        "【显式能力清单（唯一能力注册表 visual_capability_routing）】",
        f"registryVersion: {REGISTRY_VERSION}",
    ]
    for entry in capability_catalog():
        lines.append(json.dumps(entry, ensure_ascii=False, sort_keys=True))
    lines.append("只能从上述已登记能力中选择 capabilityId；不要编造或改写 id。")
    return "\n".join(lines)


def _prompt_for(sample: Mapping[str, Any], arm: Mapping[str, Any]) -> dict[str, Any]:
    variant = arm["promptVariant"]
    variant_block = (
        _current_contract_prompt()
        if variant == "current_contract"
        else _explicit_capability_list_prompt()
    )
    skill_block = ""
    if arm["skillMounted"]:
        skill_block = (
            "\n\n【挂载的 Learning UI 选择 Skill】\n"
            + selection_skill.render_learning_ui_selection_guidance()
        )
    system = (
        "你是知返 Learning UI 表达选择评测的答题模型。只输出一个 JSON 对象，不要额外文字或代码块。\n"
        "必须返回字段：intent, capabilityId, renderer, summaryMarkdown, "
        "steps, textAlternative, visualization, selectionReason。\n"
        "steps 为非空数组，每项形如 {\"label\": string, \"text\": string}；"
        "selectionReason 说明为什么选择该能力；"
        "textAlternative 是 <=400 字的纯文本替代，覆盖学习内容的必需概念；"
        "visualization 必须符合当前合同对象形状，needed 为布尔值，type/medium 至少给一个，"
        "genre/rationale/learningIntent 非空；needed=true 时必须同时给出受支持载荷，"
        "needed=false 时不得给出 svg/scene/demo 载荷。\n"
        + variant_block
        + skill_block
    )
    user = "\n".join(
        [
            "学习上下文（只读数据）：",
            f"- workspaceId: {sample['workspaceId']}",
            f"- workspaceRevision: {sample['workspaceRevision']}",
            f"- objectiveId: {sample['objectiveId']}",
            f"- activityId: {sample['activityId']}",
            f"- activityKind: {sample['activityKind']}",
            f"- artifactId: {sample['artifactId']}",
            f"- artifactRevision: {sample['artifactRevision']}",
            f"- sourceRevisionId: {sample['sourceRevisionId']}",
            f"- 标题: {sample['title']}",
            f"- 分层: {sample['layer']}",
            f"- 显式学习意图: {sample['intent']}",
            f"- 摘要、步骤与文本替代必须覆盖的概念: {'、'.join(sample['requiredConcepts'])}",
            "请选择一个已登记能力，并按以上合同输出 JSON。",
        ]
    )
    return {"systemPrompt": system, "userPrompt": user}


def _planned_calls(sample_count: int) -> int:
    return sample_count * len(ARM_SPECS)


def _max_calls(planned_calls: int) -> int:
    return planned_calls + math.ceil(planned_calls * RETRY_RESERVE_RATIO)


def _baseline_refs() -> dict[str, Any]:
    def rev(expression: str) -> str | None:
        try:
            completed = subprocess.run(
                ["git", "-C", str(ROOT), "rev-parse", "--verify", expression],
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return completed.stdout.strip() or None if completed.returncode == 0 else None

    return {"gitHead": rev("HEAD^{commit}"), "gitTree": rev("HEAD^{tree}")}


def build_plan(samples: Sequence[Mapping[str, Any]] | None = None) -> dict[str, Any]:
    if samples is None:
        loaded, meta = load_frozen_samples()
        sample_list = loaded
    else:
        sample_list = [dict(item) for item in samples]
        meta = _meta(
            sample_list,
            "custom:samples" if samples is not None else str(SAMPLE_PATH.relative_to(ROOT)),
        )
    planned_calls = _planned_calls(len(sample_list))
    ceiling = _max_calls(planned_calls)
    arms = [
        {
            "id": arm["id"],
            "label": arm["label"],
            "promptVariant": arm["promptVariant"],
            "skillMounted": arm["skillMounted"],
            "callsPerSample": 1,
            "samples": len(sample_list),
        }
        for arm in ARM_SPECS
    ]
    plan: dict[str, Any] = {
        "schema": SCHEMA,
        "issue": ISSUE,
        "mode": "plan",
        "status": "NOT RUN",
        "failClosed": False,
        "failClosedReasons": [],
        "sampleSet": meta,
        "arms": arms,
        "promptVariants": list(PROMPT_VARIANTS),
        "skillModes": [False, True],
        "plannedCalls": planned_calls,
        "maxCalls": ceiling,
        "retryReserve": {
            "ratio": RETRY_RESERVE_RATIO,
            "calls": ceiling - planned_calls,
        },
        "budget": {
            "budgetUsd": None,
            "budgetStatus": "NOT SET — requires explicit user authorization",
            "maxCalls": ceiling,
            "estimatedInputTokens": ESTIMATED_INPUT_TOKENS,
            "estimatedOutputTokens": ESTIMATED_OUTPUT_TOKENS,
            "estimationMethod": "local chars/4 estimate, not provider tokenizer",
            "costEstimateUsd": None,
            "providerCostStatus": "UNKNOWN",
        },
        "provider": {
            "profile": None,
            "requestedModel": None,
            "responseModels": [],
            "providerCostStatus": "UNKNOWN",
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
            "stoppedReason": None,
        },
        "denominators": {
            "plannedCases": planned_calls,
            "eligibleCases": planned_calls,
            "formalDenominator": 0,
            "attemptedCases": 0,
            "completedCases": 0,
            "failedCases": 0,
            "notRun": planned_calls,
            "unknown": 0,
            "error": 0,
            "excludedFromDenominator": 0,
        },
        "evidenceLevels": {
            "L1": {
                "label": EVIDENCE_LABELS["L1"],
                "status": "NOT RUN",
                "denominator": 0,
                "error": 0,
                "notRun": 0,
                "inL3Denominator": False,
            },
            "L2": {
                "label": EVIDENCE_LABELS["L2"],
                "status": "NOT RUN",
                "denominator": 0,
                "error": 0,
                "notRun": 0,
                "inL3Denominator": False,
            },
            "L3": {
                "label": EVIDENCE_LABELS["L3"],
                "status": "NOT RUN",
                "denominator": 0,
                "plannedCases": planned_calls,
                "completedCases": 0,
                "failedCases": 0,
                "unknown": 0,
                "error": 0,
                "notRun": planned_calls,
                "inL3Denominator": True,
            },
            "L4": {
                "label": EVIDENCE_LABELS["L4"],
                "status": "NOT RUN",
                "denominator": 0,
                "error": 0,
                "notRun": 0,
                "inL3Denominator": False,
                "note": "L4 真人学习效果不进入 L3 分母，也不能从 L3 推断。",
            },
        },
        "cases": [],
        "failures": [],
        "failureCounts": {},
        "byArm": {},
        "criteria": {},
        "preflightFailures": [],
        "harnessFailures": [],
        "excludedFromDenominator": [],
        "baseline": _baseline_refs(),
        "requiredAuthorizationFlags": list(REQUIRED_AUTHORIZATION_FLAGS),
        "boundary": (
            "L3 只评估真实模型 Learning UI 选择与合同行为；L4 真人学习效果保持 NOT RUN，"
            "不进入 L3 分母，也不从 L3 结果推断学习收益。"
        ),
    }
    return plan


def _positive_finite_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        numeric = float(value)
    except (OverflowError, ValueError):
        return False
    return math.isfinite(numeric) and numeric > 0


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
    planned_calls: int = 32,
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
    ceiling = planned_calls + math.ceil(planned_calls * RETRY_RESERVE_RATIO)
    if not isinstance(max_calls, int) or isinstance(max_calls, bool) or max_calls <= 0:
        problems.append("max_calls must be a positive integer")
    else:
        if max_calls < planned_calls:
            problems.append(f"planned calls {planned_calls} exceed max_calls={max_calls}")
        if max_calls > ceiling:
            problems.append(f"max_calls {max_calls} exceeds retry ceiling {ceiling}")
    if not _positive_finite_number(budget_usd):
        problems.append("budget_usd must be a finite positive number")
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
    if cost is None:
        cost_usd = None
        cost_status = "UNKNOWN"
    elif (
        not isinstance(cost, (int, float))
        or isinstance(cost, bool)
        or not math.isfinite(float(cost))
        or float(cost) < 0
    ):
        return None, "invalid_costUsd"
    else:
        cost_usd = float(cost)
        cost_status = "KNOWN"
    return {
        "reply": reply,
        "responseModel": model,
        "usage": {
            "calls": 1,
            "inputTokens": int(input_tokens),
            "outputTokens": int(output_tokens),
        },
        "latencyMs": float(latency),
        "costUsd": cost_usd,
        "costStatus": cost_status,
    }, None


def _parse_reply(
    reply: str,
) -> tuple[dict[str, Any] | None, str | None, str | None]:
    text = reply.strip()
    if text.startswith("```"):
        return None, "invalid_reply_json", "invalid_reply_json:fenced_reply"
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, ValueError) as exc:
        return None, "invalid_reply_json", f"invalid_reply_json:{type(exc).__name__}"
    if not isinstance(parsed, dict):
        return None, "reply_not_object", f"reply_not_object:{type(parsed).__name__}"
    return parsed, None, None


def _identity_for(sample: Mapping[str, Any]) -> renderer.RendererIdentity:
    return renderer.RendererIdentity(
        activity=contract.ActivityIdentity(
            activity_id=str(sample["activityId"]),
            activity_kind=str(sample["activityKind"]),
            objective_id=str(sample["objectiveId"]),
        ),
        revision=contract.RevisionBinding(
            artifact_id=str(sample["artifactId"]),
            revision=int(sample["artifactRevision"]),
        ),
        learner_action=contract.LearnerAction(
            action=contract.SUBMIT_ACTION,
            component_id="answer-eval",
            component_schema_ref=contract.ANSWER_SCHEMA_REF,
            submission_owner=contract.SUBMISSION_OWNER,
            submission_entry=contract.SUBMISSION_ENTRY,
        ),
        provenance=renderer.read_sources(
            [
                {"kind": "study_thread", "id": str(sample["workspaceId"])},
                {
                    "kind": "learning_unit",
                    "id": str(sample["sourceLearningUnitId"]),
                    "documentId": str(sample["sourceDocumentId"]),
                    "contentRevisionId": str(sample["sourceRevisionId"]),
                },
            ]
        ),
    )


def _empty_scores(reason: str) -> dict[str, Any]:
    return {
        name: {"status": "NOT RUN", "reason": reason} for name in CRITERIA
    }


def _score_reply(
    parsed: Mapping[str, Any],
    sample: Mapping[str, Any],
    expected: Mapping[str, Any],
    identity: renderer.RendererIdentity,
) -> tuple[dict[str, Any], list[str]]:
    failure_types: list[str] = []
    contract_problems: list[str] = []
    for key in REQUIRED_REPLY_KEYS:
        if key not in parsed:
            contract_problems.append(f"missing_field:{key}")
    if parsed.get("intent") != sample["intent"]:
        contract_problems.append("intent_mismatch")
    summary = parsed.get("summaryMarkdown")
    if not isinstance(summary, str) or not summary.strip():
        contract_problems.append("summaryMarkdown_invalid")
    if not isinstance(parsed.get("selectionReason"), str) or not str(
        parsed.get("selectionReason") or ""
    ).strip():
        contract_problems.append("selectionReason_invalid")
    steps = parsed.get("steps")
    points: list[str] = []
    if not isinstance(steps, list) or not steps:
        contract_problems.append("steps_invalid")
    else:
        for step in steps:
            if (
                not isinstance(step, Mapping)
                or not isinstance(step.get("text"), str)
                or not str(step.get("text")).strip()
            ):
                contract_problems.append("steps_invalid")
                break
            points.append(str(step["text"]))
    text_alternative: str | None = None
    try:
        text_alternative = explainer_fallback.parse_text_alternative(
            parsed.get("textAlternative")
        )
    except ValueError as exc:
        contract_problems.append(f"textAlternative_invalid:{type(exc).__name__}")
    if text_alternative is None:
        contract_problems.append("textAlternative_missing")
    plan = None
    try:
        plan = explainer_visualization_plan.parse_visualization_plan(
            parsed.get("visualization")
        )
        explainer_visualization_plan.validate_plan_consistency(parsed, plan)
    except Exception as exc:  # noqa: BLE001 - contract validation records model faults
        contract_problems.append(f"visualization_invalid:{type(exc).__name__}")

    selected = parsed.get("capabilityId") if isinstance(parsed.get("capabilityId"), str) else None
    registered = capability_by_id(selected) is not None if selected else False
    matched = selected == expected.get("capabilityId")
    capability_status = "PASS" if registered and matched else "FAIL"
    if not registered:
        failure_types.append("unregistered_capability")
    elif not matched:
        failure_types.append("capability_mismatch")

    contract_status = "PASS" if not contract_problems else "FAIL"
    if contract_problems:
        failure_types.append("contract_invalid")

    text_obj = None
    fallback_score: dict[str, Any]
    if isinstance(summary, str) and points and text_alternative is not None:
        try:
            text_obj = renderer_text.text_fallback(
                summary,
                points,
                text_alternative=text_alternative,
                required_concepts=list(sample["requiredConcepts"]),
            )
            fallback_score = {
                "status": "PASS" if text_obj.complete else "FAIL",
                "complete": text_obj.complete,
                "recall": text_obj.completeness["recall"],
                "threshold": text_obj.completeness["threshold"],
                "diagnostic": text_obj.diagnostic,
                "missingConcepts": list(text_obj.completeness["missingConcepts"]),
            }
            if not text_obj.complete:
                failure_types.append("fallback_incomplete")
        except Exception as exc:  # noqa: BLE001 - fallback scoring records model faults
            fallback_score = {
                "status": "FAIL",
                "complete": False,
                "error": type(exc).__name__,
            }
            failure_types.append("fallback_incomplete")
    else:
        fallback_score = {
            "status": "FAIL",
            "complete": False,
            "diagnostic": "text_missing",
        }
        failure_types.append("fallback_incomplete")

    declared_renderer = parsed.get("renderer") if isinstance(parsed.get("renderer"), str) else None
    renderer_selection = None
    renderer_score: dict[str, Any]
    if registered and selected:
        expected_renderer = renderer.renderer_for_capability(selected)
        try:
            renderer_selection = renderer.select_renderer(
                identity,
                chain=(selected,),
                text=text_obj,
            )
            passed = (
                renderer_selection.renderer == expected_renderer
                and declared_renderer == expected_renderer
            )
            renderer_score = {
                "status": "PASS" if passed else "FAIL",
                "selectedCapability": selected,
                "expectedRenderer": expected_renderer,
                "declaredRenderer": declared_renderer,
                "renderer": renderer_selection.renderer,
                "mount": renderer_selection.mount,
                "degraded": renderer_selection.degraded,
            }
            if not passed:
                failure_types.append("renderer_failed")
        except Exception as exc:  # noqa: BLE001 - renderer scoring records model faults
            renderer_score = {
                "status": "FAIL",
                "selectedCapability": selected,
                "error": type(exc).__name__,
            }
            failure_types.append("renderer_failed")
    else:
        renderer_score = {
            "status": "FAIL",
            "selectedCapability": selected,
            "error": "capability_not_registered",
        }
        failure_types.append("renderer_failed")

    trace_document: dict[str, Any] = {}
    if renderer_selection is not None:
        trace_document = renderer_selection.trace_document()
        trace_document.update(
            {
                "objectiveId": sample["objectiveId"],
                "sourceRevisionIds": [sample["sourceRevisionId"]],
                "intent": parsed.get("intent"),
                "selectedCapability": selected,
                "selectionReason": parsed.get("selectionReason"),
                "activityEffect": renderer.ACTIVITY_EFFECT,
                "masteryClaim": selection.MASTERY_CLAIM_NONE,
            }
        )
    missing_trace = [key for key in TRACE_REQUIRED_KEYS if key not in trace_document]
    trace_problems: list[str] = []
    if missing_trace:
        trace_problems.append("missing_keys")
    if trace_document.get("activityId") != sample["activityId"]:
        trace_problems.append("activity_mismatch")
    if trace_document.get("artifactId") != sample["artifactId"]:
        trace_problems.append("artifact_mismatch")
    if trace_document.get("contractRevision") != sample["artifactRevision"]:
        trace_problems.append("revision_mismatch")
    if trace_document.get("objectiveId") != sample["objectiveId"]:
        trace_problems.append("objective_mismatch")
    if sample["sourceRevisionId"] not in line_of(trace_document.get("sourceRevisionIds")):
        trace_problems.append("source_revision_missing")
    if not trace_document.get("selectedCapability"):
        trace_problems.append("selected_capability_missing")
    if not trace_document.get("renderer") or not trace_document.get("mount"):
        trace_problems.append("renderer_fact_missing")
    if not isinstance(trace_document.get("fallbackChain"), list) or not trace_document.get("fallbackChain"):
        trace_problems.append("fallback_chain_missing")
    if not isinstance(trace_document.get("reasonCodes"), list):
        trace_problems.append("reason_codes_missing")
    if not isinstance(trace_document.get("selectionReason"), str) or not str(
        trace_document.get("selectionReason") or ""
    ).strip():
        trace_problems.append("selection_reason_missing")
    if trace_document.get("activityEffect") != renderer.ACTIVITY_EFFECT:
        trace_problems.append("activity_effect_not_none")
    if trace_document.get("masteryClaim") != selection.MASTERY_CLAIM_NONE:
        trace_problems.append("mastery_claim_not_none")
    trace_status = "PASS" if not trace_problems else "FAIL"
    if trace_problems:
        failure_types.append("trace_incomplete")

    scores = {
        "capabilitySelection": {
            "status": capability_status,
            "selectedCapability": selected,
            "registered": registered,
            "matchedExpected": matched,
            "expectedCapability": expected.get("capabilityId"),
        },
        "contractValidity": {
            "status": contract_status,
            "problems": contract_problems,
            "missingKeys": [p for p in contract_problems if p.startswith("missing_field:")],
        },
        "rendererSuccess": renderer_score,
        "fallbackQuality": fallback_score,
        "traceCompleteness": {
            "status": trace_status,
            "missingKeys": missing_trace,
            "problems": trace_problems,
            "trace": trace_document,
        },
    }
    return scores, failure_types


def line_of(value: Any) -> Sequence[Any]:
    return value if isinstance(value, Sequence) and not isinstance(value, (str, bytes)) else ()


def _not_run_report(
    plan: dict[str, Any],
    eligible_cases: list[str],
    excluded: list[dict[str, Any]],
    preflight_failures: list[str],
    harness_failures: list[dict[str, Any]],
    reasons: list[str],
) -> dict[str, Any]:
    plan["status"] = "NOT RUN"
    plan["failClosed"] = True
    plan["failClosedReasons"] = list(reasons)
    plan["preflightFailures"] = list(preflight_failures)
    plan["harnessFailures"] = list(harness_failures)
    plan["excludedFromDenominator"] = list(excluded)
    plan["cases"] = []
    plan["failures"] = []
    plan["failureCounts"] = {}
    plan["byArm"] = {}
    plan["criteria"] = {
        name: {"PASS": 0, "FAIL": 0, "NOT RUN": len(eligible_cases)}
        for name in CRITERIA
    }
    excluded_count = sum(
        len(record.get("caseIds", [])) for record in excluded
    )
    plan["denominators"].update(
        {
            "eligibleCases": len(eligible_cases),
            "formalDenominator": 0,
            "attemptedCases": 0,
            "completedCases": 0,
            "failedCases": 0,
            "notRun": len(eligible_cases),
            "unknown": 0,
            "error": 0,
            "excludedFromDenominator": excluded_count,
        }
    )
    plan["modelInvocation"].update(
        {
            "status": "NOT RUN",
            "reason": "; ".join(reasons),
            "callsPlanned": len(eligible_cases),
            "callsMade": 0,
            "retries": 0,
            "stoppedReason": "; ".join(reasons),
        }
    )
    plan["budget"].update(
        {
            "callsMade": 0,
            "retries": 0,
            "costSpentUsd": None,
            "costStatus": "UNKNOWN",
            "providerCostStatus": "UNKNOWN",
            "unaccountedCalls": 0,
            "withinBudget": None,
        }
    )
    plan["provider"]["providerCostStatus"] = "UNKNOWN"
    plan["evidenceLevels"]["L3"].update(
        {
            "status": "NOT RUN",
            "denominator": 0,
            "completedCases": 0,
            "failedCases": 0,
            "unknown": 0,
            "error": 0,
            "notRun": len(eligible_cases),
            "reason": "; ".join(reasons),
        }
    )
    l1_status = (
        "NOT RUN"
        if preflight_failures
        else ("FAIL" if harness_failures else "PASS")
    )
    plan["evidenceLevels"]["L1"].update(
        {
            "status": l1_status,
            "denominator": len(eligible_cases),
            "error": len(harness_failures),
            "notRun": len(eligible_cases),
        }
    )
    return plan


def run_evaluation(
    *,
    enable_real_model: bool = False,
    allow_real_model_cost: bool = False,
    provider_profile: str = "",
    model: str = "",
    max_calls: Any = 0,
    budget_usd: Any = 0,
    statement: str = "",
    sender: Any = None,
    preflight_problems: Sequence[str] | None = None,
    harness_problems: Sequence[str] | None = None,
    samples: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    raw_samples: list[Any]
    if samples is None:
        loaded, meta = load_frozen_samples()
        raw_samples = list(loaded)
    else:
        raw_samples = [dict(item) if isinstance(item, Mapping) else item for item in samples]
        meta = _meta([item for item in raw_samples if isinstance(item, Mapping)], "custom:samples")
    plan = build_plan([item for item in raw_samples if isinstance(item, Mapping)] if samples is not None else None)
    plan["mode"] = "run"
    plan["sampleSet"] = meta
    planned_calls = _planned_calls(len(raw_samples))
    plan["plannedCalls"] = planned_calls
    plan["maxCalls"] = _max_calls(planned_calls)
    plan["retryReserve"] = {
        "ratio": RETRY_RESERVE_RATIO,
        "calls": plan["maxCalls"] - planned_calls,
    }
    plan["denominators"]["plannedCases"] = planned_calls

    harness_failures: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    valid_samples: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for sample in raw_samples:
        problems = validate_sample(sample)
        sample_id = sample.get("id") if isinstance(sample, Mapping) else None
        if isinstance(sample_id, str) and sample_id in seen_ids:
            problems.append(f"duplicate sample id: {sample_id}")
        if isinstance(sample_id, str):
            seen_ids.add(sample_id)
        if problems:
            case_ids = [
                f"{sample_id}:{arm_id}"
                for arm_id in ARM_IDS
            ] if isinstance(sample_id, str) else []
            harness_failures.append(
                {
                    "kind": "malformed_sample",
                    "sampleId": sample_id,
                    "problems": problems,
                }
            )
            excluded.append(
                {
                    "scope": "harness",
                    "sampleId": sample_id,
                    "caseIds": case_ids,
                    "reason": "malformed_harness",
                    "detail": "; ".join(problems),
                }
            )
        else:
            valid_samples.append(dict(sample))
    explicit_harness = [
        str(problem) for problem in (harness_problems or ()) if str(problem)
    ]
    for problem in explicit_harness:
        harness_failures.append(
            {"kind": "malformed_harness", "problems": [problem]}
        )

    expected_by_sample: dict[str, dict[str, Any]] = {}
    for sample in list(valid_samples):
        try:
            expected_by_sample[str(sample["id"])] = expected_selection(sample)
        except Exception as exc:  # noqa: BLE001 - harness failure is recorded and excluded
            harness_failures.append(
                {
                    "kind": "expected_selection_failed",
                    "sampleId": sample.get("id"),
                    "problems": [type(exc).__name__],
                }
            )
            excluded.append(
                {
                    "scope": "harness",
                    "sampleId": sample.get("id"),
                    "caseIds": [f"{sample['id']}:{arm_id}" for arm_id in ARM_IDS],
                    "reason": "malformed_harness",
                    "detail": type(exc).__name__,
                }
            )
            valid_samples.remove(sample)

    if explicit_harness:
        excluded.append(
            {
                "scope": "harness",
                "caseIds": [
                    f"{sample['id']}:{arm_id}"
                    for sample in valid_samples
                    for arm_id in ARM_IDS
                ],
                "reason": "malformed_harness",
                "detail": "; ".join(explicit_harness),
            }
        )

    eligible_cases = [
        f"{sample['id']}:{arm_id}" for sample in valid_samples for arm_id in ARM_IDS
    ]
    auth_problems = authorization_problems(
        enable_real_model=enable_real_model,
        allow_real_model_cost=allow_real_model_cost,
        provider_profile=provider_profile,
        model=model,
        max_calls=max_calls,
        budget_usd=budget_usd,
        statement=statement,
        sender=sender,
        planned_calls=planned_calls,
    )
    preflight_failures = list(auth_problems) + [
        str(item) for item in (preflight_problems or ()) if str(item)
    ]
    global_harness = [item for item in harness_failures if item.get("kind") == "malformed_harness"]
    plan["authorization"].update(
        {
            "enableRealModel": bool(enable_real_model),
            "allowRealModelCost": bool(allow_real_model_cost),
            "providerProfile": provider_profile or None,
            "model": model or None,
            "maxCalls": max_calls,
            "budgetUsd": float(budget_usd) if _positive_finite_number(budget_usd) else None,
            "authorizationStatement": statement or None,
            "sender": getattr(sender, "__name__", None) if sender is not None else None,
            "authorized": False,
            "problems": list(preflight_failures),
        }
    )
    plan["budget"].update(
        {
            "budgetUsd": float(budget_usd) if _positive_finite_number(budget_usd) else None,
            "maxCalls": max_calls,
        }
    )
    if preflight_failures or global_harness or not valid_samples:
        reasons = list(preflight_failures)
        if global_harness:
            reasons.extend(
                "; ".join(item.get("problems", [])) for item in global_harness
            )
        if not valid_samples:
            reasons.append("no valid samples remain after harness validation")
        if preflight_failures:
            excluded.append(
                {
                    "scope": "preflight",
                    "caseIds": list(eligible_cases),
                    "reason": "preflight_failed",
                    "detail": "; ".join(preflight_failures),
                }
            )
        return _not_run_report(
            plan,
            eligible_cases,
            excluded,
            preflight_failures,
            harness_failures,
            reasons,
        )

    plan["authorization"]["authorized"] = True
    plan["budget"]["budgetStatus"] = "AUTHORIZED"
    plan["provider"].update(
        {
            "profile": provider_profile,
            "requestedModel": model,
            "note": "authorized controlled run",
        }
    )
    assert sender is not None
    cases: list[dict[str, Any]] = []
    for sample in valid_samples:
        for arm in ARM_SPECS:
            cases.append(
                {
                    "caseId": f"{sample['id']}:{arm['id']}",
                    "sampleId": sample["id"],
                    "layer": sample.get("layer"),
                    "arm": arm["id"],
                    "promptVariant": arm["promptVariant"],
                    "skillMounted": arm["skillMounted"],
                    "intent": sample["intent"],
                    "status": "not_run",
                    "attempts": 0,
                    "callsMade": 0,
                    "failureType": None,
                    "failureTypes": [],
                    "failureDetail": None,
                    "failureCategories": list(CRITERIA),
                    "scores": _empty_scores("not_run"),
                    "provider": None,
                    "providerCostStatus": "UNKNOWN",
                    "costUsd": None,
                    "detail": None,
                }
            )
    calls_made = 0
    retries_used = 0
    cost_spent = 0.0
    known_cost_calls = 0
    unknown_cost_calls = 0
    response_models: list[str] = []
    stopped_reason: str | None = None
    ceiling = int(max_calls)
    plan["modelInvocation"]["callsPlanned"] = len(cases)

    def budget_exhausted() -> bool:
        nonlocal stopped_reason
        if stopped_reason and stopped_reason.startswith("budget_usd"):
            return True
        if unknown_cost_calls == 0 and cost_spent >= float(budget_usd):
            stopped_reason = f"budget_usd={budget_usd} exhausted"
            return True
        return False

    def call_case(case: dict[str, Any], sample: Mapping[str, Any]) -> bool:
        nonlocal calls_made, cost_spent, known_cost_calls, unknown_cost_calls, stopped_reason
        if calls_made >= ceiling:
            stopped_reason = f"max_calls={ceiling} reached"
            return False
        if budget_exhausted():
            return False
        arm = ARM_BY_ID[case["arm"]]
        request = {
            "model": model,
            **_prompt_for(sample, arm),
            "sampleId": sample.get("id"),
            "arm": case["arm"],
        }
        started = time.monotonic()
        sender_detail: str | None = None
        try:
            raw_result = sender(request)
            sender_error: str | None = None
        except Exception as exc:  # noqa: BLE001 - eval records sender failures
            raw_result = None
            sender_error = "sender_error"
            sender_detail = f"sender_error:{type(exc).__name__}"
        elapsed_ms = round((time.monotonic() - started) * 1000, 2)
        calls_made += 1
        case["attempts"] = int(case["attempts"]) + 1
        case["callsMade"] = int(case["callsMade"]) + 1
        case["failureTypes"] = []
        case["failureDetail"] = None
        if sender_error is not None or raw_result is None:
            error = sender_error or "sender_error"
            unknown_cost_calls += 1
            case["status"] = "failed"
            case["failureType"] = error
            case["failureTypes"] = [error]
            case["failureDetail"] = sender_detail or error
            case["detail"] = case["failureDetail"]
            case["providerCostStatus"] = "UNKNOWN"
            case["costUsd"] = None
            case["scores"] = _empty_scores(error)
            return True
        normalized, validation_error = _validate_sender_result(raw_result)
        if validation_error is not None or normalized is None:
            unknown_cost_calls += 1
            case["status"] = "failed"
            case["failureType"] = "invalid_sender_result"
            case["failureTypes"] = ["invalid_sender_result"]
            case["failureDetail"] = validation_error or "invalid_sender_result"
            case["detail"] = case["failureDetail"]
            case["providerCostStatus"] = "UNKNOWN"
            case["costUsd"] = None
            case["scores"] = _empty_scores("invalid_sender_result")
            return True
        case["provider"] = {
            "responseModel": normalized["responseModel"],
            "usage": normalized["usage"],
            "latencyMs": normalized["latencyMs"],
            "clientElapsedMs": elapsed_ms,
        }
        response_models.append(str(normalized["responseModel"]))
        case["providerCostStatus"] = normalized["costStatus"]
        case["costUsd"] = normalized["costUsd"]
        if normalized["costStatus"] == "KNOWN":
            known_cost_calls += 1
            cost_spent += float(normalized["costUsd"])
        else:
            unknown_cost_calls += 1
        if normalized["costStatus"] == "KNOWN" and cost_spent > float(budget_usd):
            stopped_reason = f"budget_usd={budget_usd} exceeded"
            case["status"] = "failed"
            case["failureType"] = "budget_exceeded"
            case["failureTypes"] = ["budget_exceeded"]
            case["detail"] = f"spent={round(cost_spent, 6)}"
            case["scores"] = _empty_scores("budget_exceeded")
            return False
        parsed, parse_error, parse_detail = _parse_reply(normalized["reply"])
        if parse_error is not None or parsed is None:
            error = parse_error or "invalid_reply_json"
            case["status"] = "failed"
            case["failureType"] = error
            case["failureTypes"] = [error]
            case["failureDetail"] = parse_detail or error
            case["detail"] = case["failureDetail"]
            case["scores"] = _empty_scores(error)
            return True
        expected = expected_by_sample[str(sample["id"])]
        scores, failure_types = _score_reply(
            parsed, sample, expected, _identity_for(sample)
        )
        case["scores"] = scores
        case["failureTypes"] = failure_types
        case["failureType"] = failure_types[0] if failure_types else None
        case["status"] = "failed" if failure_types else "completed"
        case["detail"] = parsed
        return True

    by_id = {str(sample["id"]): sample for sample in valid_samples}
    for case in cases:
        if not call_case(case, by_id[str(case["sampleId"])]):
            break
    failed = [case for case in cases if case["status"] == "failed"]
    for case in failed:
        if stopped_reason:
            break
        if calls_made >= ceiling:
            stopped_reason = f"max_calls={ceiling} reached"
            break
        if case["failureTypes"] and case["failureTypes"][0] == "budget_exceeded":
            continue
        retries_used += 1
        call_case(case, by_id[str(case["sampleId"])])

    attempted = [case for case in cases if case["callsMade"] > 0]
    completed = [case for case in cases if case["status"] == "completed"]
    errors = [case for case in cases if case["status"] == "failed"]
    not_run = [case for case in cases if case["callsMade"] == 0]
    cost_unknown_cases = [
        case for case in attempted if case["providerCostStatus"] == "UNKNOWN"
    ]
    failure_counts: dict[str, int] = {}
    failures: list[dict[str, Any]] = []
    for case in errors:
        for failure_type in case["failureTypes"] or ["unknown_failure"]:
            failure_counts[failure_type] = failure_counts.get(failure_type, 0) + 1
        failures.append(
            {
                "caseId": case["caseId"],
                "arm": case["arm"],
                "sampleId": case["sampleId"],
                "failureType": case["failureType"],
                "failureTypes": list(case["failureTypes"]),
                "failureDetail": case.get("failureDetail"),
                "detail": case["detail"] if isinstance(case["detail"], str) else None,
            }
        )

    def model_identity(case: Mapping[str, Any]) -> str:
        provider = case.get("provider")
        if isinstance(provider, Mapping):
            model_name = provider.get("responseModel")
            if isinstance(model_name, str) and model_name.strip():
                return model_name
        return "UNKNOWN"

    by_arm: dict[str, dict[str, Any]] = {}
    criteria_summary: dict[str, Any] = {}
    for arm in ARM_SPECS:
        arm_cases = [case for case in cases if case["arm"] == arm["id"]]
        model_ids = sorted({model_identity(case) for case in arm_cases})
        by_arm[arm["id"]] = {}
        for model_id in model_ids:
            group = [case for case in arm_cases if model_identity(case) == model_id]
            group_attempted = [case for case in group if case["callsMade"] > 0]
            by_arm[arm["id"]][model_id] = {
                "arm": arm["id"],
                "model": model_id,
                "label": arm["label"],
                "promptVariant": arm["promptVariant"],
                "skillMounted": arm["skillMounted"],
                "formalCases": len(group),
                "attempted": len(group_attempted),
                "completed": sum(1 for case in group if case["status"] == "completed"),
                "failed": sum(1 for case in group if case["status"] == "failed"),
                "notRun": sum(1 for case in group if case["callsMade"] == 0),
                "criteria": {
                    name: {
                        "PASS": sum(
                            1
                            for case in group_attempted
                            if case["scores"].get(name, {}).get("status") == "PASS"
                        ),
                        "FAIL": sum(
                            1
                            for case in group_attempted
                            if case["scores"].get(name, {}).get("status") == "FAIL"
                        ),
                    }
                    for name in CRITERIA
                },
                "providerCostStatus": (
                    "KNOWN"
                    if group_attempted
                    and all(
                        case["providerCostStatus"] == "KNOWN"
                        for case in group_attempted
                    )
                    else "UNKNOWN"
                ),
            }
            criteria_summary[f"{arm['id']}|{model_id}"] = {
                "arm": arm["id"],
                "model": model_id,
                "criteria": {
                    name: {
                        "PASS": sum(
                            1
                            for case in group_attempted
                            if case["scores"].get(name, {}).get("status") == "PASS"
                        ),
                        "FAIL": sum(
                            1
                            for case in group_attempted
                            if case["scores"].get(name, {}).get("status") == "FAIL"
                        ),
                        "NOT RUN": sum(
                            1 for case in group if case["callsMade"] == 0
                        ),
                    }
                    for name in CRITERIA
                },
            }
    cost_status = (
        "KNOWN"
        if attempted and unknown_cost_calls == 0
        else "UNKNOWN"
    )
    within_budget: bool | None
    if cost_status == "KNOWN":
        within_budget = cost_spent <= float(budget_usd)
    else:
        within_budget = False if cost_spent > float(budget_usd) else None
    plan["cases"] = cases
    plan["failures"] = failures
    plan["failureCounts"] = failure_counts
    plan["byArm"] = by_arm
    plan["criteria"] = criteria_summary
    plan["excludedFromDenominator"] = list(excluded)
    plan["preflightFailures"] = []
    plan["harnessFailures"] = harness_failures
    plan["status"] = (
        "COMPLETED"
        if not errors and not not_run and stopped_reason is None
        else "PARTIAL"
    )
    if stopped_reason:
        plan["failClosed"] = True
        plan["failClosedReasons"].append(stopped_reason)
    plan["provider"].update(
        {
            "modelVersion": response_models[0] if response_models else None,
            "responseModels": sorted(set(response_models)),
            "modelConsistent": len(set(response_models)) <= 1,
            "providerCostStatus": cost_status,
        }
    )
    plan["budget"].update(
        {
            "callsMade": calls_made,
            "retries": retries_used,
            "costSpentUsd": round(cost_spent, 6) if known_cost_calls else None,
            "costStatus": cost_status,
            "providerCostStatus": cost_status,
            "unaccountedCalls": unknown_cost_calls,
            "withinBudget": within_budget,
        }
    )
    plan["modelInvocation"] = {
        "status": "COMPLETED" if plan["status"] == "COMPLETED" else "PARTIAL",
        "callsPlanned": len(cases),
        "callsMade": calls_made,
        "retries": retries_used,
        "stoppedReason": stopped_reason,
    }
    excluded_count = sum(len(record.get("caseIds", [])) for record in excluded)
    formal_denominator = len(cases)
    plan["denominators"] = {
        "plannedCases": planned_calls,
        "eligibleCases": len(cases),
        "formalDenominator": formal_denominator,
        "attemptedCases": len(attempted),
        "completedCases": len(completed),
        "failedCases": len(errors),
        "notRun": len(not_run),
        "unknown": len(cost_unknown_cases),
        "error": len(errors),
        "excludedFromDenominator": excluded_count,
    }
    plan["evidenceLevels"]["L1"] = {
        "label": EVIDENCE_LABELS["L1"],
        "status": "PASS" if not harness_failures else "FAIL",
        "denominator": formal_denominator,
        "error": len(harness_failures),
        "notRun": 0,
        "inL3Denominator": False,
    }
    plan["evidenceLevels"]["L2"] = {
        "label": EVIDENCE_LABELS["L2"],
        "status": "NOT RUN",
        "denominator": 0,
        "error": 0,
        "notRun": 0,
        "inL3Denominator": False,
        "note": "合成回放与受控夹具证据归 #1177；本报告不把它们当作真实模型结果。",
    }
    plan["evidenceLevels"]["L3"] = {
        "label": EVIDENCE_LABELS["L3"],
        "status": plan["status"],
        "denominator": formal_denominator,
        "plannedCases": planned_calls,
        "completedCases": len(completed),
        "failedCases": len(errors),
        "unknown": len(cost_unknown_cases),
        "error": len(errors),
        "notRun": len(not_run),
        "failureCounts": dict(failure_counts),
        "inL3Denominator": True,
    }
    plan["evidenceLevels"]["L4"] = {
        "label": EVIDENCE_LABELS["L4"],
        "status": "NOT RUN",
        "denominator": 0,
        "error": 0,
        "notRun": 0,
        "inL3Denominator": False,
        "note": "L4 真人学习效果不进入 L3 分母，也不能从 L3 推断。",
    }
    return plan


def render_markdown(report: Mapping[str, Any]) -> str:
    lines = [
        f"# Learning UI L3 真实模型评测报告（#1178）",
        "",
        f"- 状态：`{report['status']}`",
        "- 证据分层：L1 静态合同 / L2 合成回放（#1177 独立）/ L3 真实模型 Learning UI 行为 / L4 真人学习效果（不从 L3 推断）",
        f"- 冻结样本：{report['sampleSet']['sampleCount']} 条，sha256 `{report['sampleSet']['sha256']}`",
        f"- 四臂：{len(report['arms'])} 臂；planned={report['plannedCalls']} max={report['maxCalls']} "
        f"made={report['modelInvocation']['callsMade']} retries={report['modelInvocation']['retries']}",
        f"- 预算：budgetUsd={report['budget'].get('budgetUsd')} "
        f"costStatus={report['budget'].get('costStatus', 'UNKNOWN')} "
        f"spentUsd={report['budget'].get('costSpentUsd')}",
        f"- Provider cost：`{report['provider'].get('providerCostStatus', 'UNKNOWN')}`",
        "",
        "| 层级 | 状态 | 分母 | unknown | error | NOT RUN | 进入 L3 分母 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for level in ("L1", "L2", "L3", "L4"):
        row = report["evidenceLevels"][level]
        lines.append(
            f"| {level} | {row.get('status')} | {row.get('denominator')} | "
            f"{row.get('unknown', 0)} | {row.get('error', 0)} | "
            f"{row.get('notRun', 0)} | {row.get('inL3Denominator')} |"
        )
    if report.get("byArm"):
        lines.extend(
            [
                "",
                "| 臂 | 模型 | 状态样本 | PASS 能力选择 | PASS 合同 | PASS renderer | PASS fallback | PASS trace | cost |",
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for arm_id, models in report["byArm"].items():
            if not isinstance(models, Mapping):
                continue
            for model_id, arm in sorted(models.items()):
                c = arm["criteria"]
                lines.append(
                    f"| {arm_id} | {model_id} | {arm['completed']}/{arm['formalCases']} | "
                    f"{c['capabilitySelection']['PASS']} | {c['contractValidity']['PASS']} | "
                    f"{c['rendererSuccess']['PASS']} | {c['fallbackQuality']['PASS']} | "
                    f"{c['traceCompleteness']['PASS']} | {arm['providerCostStatus']} |"
                )
    if report.get("failureCounts"):
        lines.extend(["", "## 失败分类", ""])
        for failure_type, count in sorted(report["failureCounts"].items()):
            lines.append(f"- `{failure_type}`: {count}")
    lines.extend(
        [
            "",
            "L3 只说明真实模型输出是否满足 Learning UI 选择、合同、renderer、fallback 与 trace 判定，"
            "不等于 L4 学习收益；真实调用必须由用户显式提供 Provider profile、USD 预算、授权声明与 sender。",
            "缺失 provider cost 保持 `UNKNOWN`；预检失败与 malformed harness 单列且不进入正式分母。",
        ]
    )
    if report.get("failClosedReasons"):
        lines.extend(["", "未运行/停止原因："])
        for reason in report["failClosedReasons"]:
            lines.append(f"- {reason}")
    return "\n".join(lines) + "\n"


def _write_report(report: Mapping[str, Any], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / "report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "report.md").write_text(render_markdown(report), encoding="utf-8")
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
    result: dict[str, Any] = {
        "reply": content,
        "responseModel": body.get("model", request["model"]),
        "usage": {
            "calls": 1,
            "inputTokens": usage.get("prompt_tokens", usage.get("input_tokens", 0)),
            "outputTokens": usage.get("completion_tokens", usage.get("output_tokens", 0)),
        },
        "latencyMs": latency_ms,
    }
    cost = usage.get("costUsd", usage.get("cost"))
    if cost is not None:
        result["costUsd"] = cost
    return result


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
        f"learning_ui_l3_eval status={report['status']} "
        f"callsMade={report['modelInvocation']['callsMade']} "
        f"retries={report['modelInvocation']['retries']} "
        f"providerCostStatus={report['provider'].get('providerCostStatus')}"
    )
    print(f"report: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
