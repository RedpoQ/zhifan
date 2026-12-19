"""V4·2a B02 (#882) · Harness 语义与行为评测矩阵（确定性，无真实模型）。

这份评测不新增 Agent、不新增评分/权重/画像系统。它用固定的 Mock 模型决定
（``harness_matrix_cases.json`` 里的 scripted fixture）和固定材料，驱动**既有**
产品所有者：路由（``skills.routing.route_skill``）、教学合同
（``teaching.effective_teaching_mode`` / ``COMPATIBLE_SKILLS``）、每 run 技能发布
（``learning_profile.publish_run_skills`` / ``run_skill_patch_text``）、Prompt 组装
（``prompt.build_prompt`` / ``build_system_prompt``）、教学决策与干预
（``teaching_decision.decide_from_learning_context`` / ``render_teaching_decision``）、
工具准入（``policy_snapshot``）、授权（``authorization``）、确认/执行/回执
（``action_dispatcher``）、运行预算（``run_service.RunLimits``）与预算登记表
（``model_budget.Budget`` / ``ACTIONS``）。

评测按意图 / 情境 / 工具 / 干预四维拆评，每维输出可机器读取的行，失败行带
固定归因：``model_choice`` / ``material_or_fact`` / ``harness_or_execution`` /
``render``。比较「仅提供事实」与「原策略」两种配置：两侧各自调用真实
``build_prompt``；事实数据必须逐项一致且完整；策略配置追加真实系统前缀与真实发布的
路由候选技能，事实配置不发布（发布所有者因缺服务端路由拒绝）。产品没有运行时拦截
模型 run 内选择的所有者；本评测只断言候选发布范围与教学决策 Prompt 约束。

真实模型教学质量与真实桌面验收本轮 NOT RUN；本模块结果只证明确定性的 Harness
语义与行为边界，不是模型质量证据。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sqlite3
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from app.services import model_budget
from app.services.agent import learning_profile, prompt as prompt_owner, teaching_decision
from app.services.agent.action_dispatcher import WriteCommand
from app.services.agent.authorization import AuthorizationError, AuthorizationService
from app.services.agent.fake_runtime import FakeRuntime, text as scripted_text, tool_result
from app.services.agent.learning_context import MaterialContext
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.policy_snapshot import create_tool_policy_snapshot
from app.services.agent.run_service import RunBudgetExceeded, RunLimits
from app.services.agent.runtime_adapter import (
    EventType,
    FinishReason,
    RuntimeConfigSnapshot,
    RuntimeOutcome,
    RuntimeStartError,
    RuntimeStartRequest,
)
from app.services.agent.skills import routing as routing_owner
from app.services.agent.skills.catalog import CATALOG
from app.services.agent.teaching import (
    COMPATIBLE_SKILLS,
    TeachingMode,
    effective_teaching_mode,
)
from app.services.agent.tools import (
    ToolNotAllowed,
    build_default_catalog,
    validate_tool_arguments,
)
from app.services.agent_store_sqlite import build_store
from app.storage import init_database
from tests.agent_support import MutableClock, default_profile, make_services

EVAL_VERSION = "zhifan_harness_semantic_eval_v1"
MATRIX_PATH = Path(__file__).with_name("harness_matrix_cases.json")

DIMENSIONS: tuple[str, ...] = ("intent", "context", "tool", "intervention")
CONFIGURATIONS: tuple[str, ...] = ("facts_only", "strategy")
FAILURE_CLASSES: tuple[str, ...] = (
    "none",
    "model_choice",
    "material_or_fact",
    "harness_or_execution",
    "render",
)
REQUIRED_TAGS: tuple[str, ...] = ("change_of_mind", "reference", "low_prompt")
REAL_MODEL_EVAL = "NOT RUN"
DESKTOP_EVAL = "NOT RUN"

ATTRIBUTION: Mapping[str, str] = {
    "intent.effective_mode": "harness_or_execution",
    "intent.offered_skills": "harness_or_execution",
    "intent.withheld_skills": "harness_or_execution",
    "intent.deterministic_selection": "harness_or_execution",
    "intent.mock_choice_published": "model_choice",
    "intent.generic_candidate_derivation": "harness_or_execution",
    "context.required_snippets": "material_or_fact",
    "context.forbidden_snippets": "harness_or_execution",
    "context.data_sections_preserved": "harness_or_execution",
    "context.strategy_adds_contract": "render",
    "context.strategy_adds_candidates": "render",
    "context.scripted_configuration_output": "render",
    "intervention.practice_skill_offered": "harness_or_execution",
    "intervention.deterministic_is_practice": "harness_or_execution",
    "intervention.owner_practice_decision": "harness_or_execution",
    "intervention.mock_practice_within_owner_allowed": "model_choice",
    "tool.policy_decision": "harness_or_execution",
    "tool.argument_gate": "harness_or_execution",
    "tool.dispatch_receipt": "harness_or_execution",
    "tool.authorization_not_revived": "harness_or_execution",
    "invariant.authorization_not_revived": "harness_or_execution",
    "invariant.revocation_not_revived": "harness_or_execution",
    "invariant.fact_source_and_unknown": "material_or_fact",
    "invariant.tool_admission_and_confirmation": "harness_or_execution",
    "invariant.budget_and_timeout": "harness_or_execution",
    "invariant.execution_and_receipt": "harness_or_execution",
    "invariant.bad_write_refused": "harness_or_execution",
    "invariant.skill_publication_scope": "harness_or_execution",
    "invariant.prefix_has_no_per_run_route": "render",
    "invariant.model_choice_cannot_cancel_protection": "model_choice",
    "invariant.generic_routing_not_case_regex": "harness_or_execution",
}


def load_matrix(path: Path | str | None = None) -> dict[str, Any]:
    source = Path(path) if path is not None else MATRIX_PATH
    return json.loads(source.read_text(encoding="utf-8"))


def validate_matrix(matrix: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(matrix, Mapping):
        return ["matrix must be a JSON object"]
    if matrix.get("evalVersion") != EVAL_VERSION:
        errors.append(f"evalVersion must be {EVAL_VERSION!r}")
    mock = matrix.get("mockModel")
    if not isinstance(mock, Mapping) or not mock.get("identity"):
        errors.append("mockModel.identity is required")
    else:
        if mock.get("realModelEval") != REAL_MODEL_EVAL:
            errors.append(f"mockModel.realModelEval must be {REAL_MODEL_EVAL!r}")
        if mock.get("desktopEval") != DESKTOP_EVAL:
            errors.append(f"mockModel.desktopEval must be {DESKTOP_EVAL!r}")

    materials = matrix.get("materials")
    if not isinstance(materials, Mapping) or not materials:
        errors.append("materials must be a non-empty object")
    else:
        required_material = {
            "documentId", "learningUnitId", "contentRevisionId", "documentTitle",
            "unitTitle", "excerpt", "charCount", "truncated", "unitStatus",
            "fingerprint",
        }
        for key, material in materials.items():
            if not isinstance(material, Mapping):
                errors.append(f"material {key} must be an object")
                continue
            missing = required_material - set(material)
            if missing:
                errors.append(f"material {key} missing keys: {sorted(missing)}")

    cases = matrix.get("cases")
    if not isinstance(cases, list) or not cases:
        return [*errors, "cases must be a non-empty list"]
    legal_modes = {mode.value for mode in TeachingMode}
    legal_skills = set(CATALOG)
    seen_ids: set[str] = set()
    seen_tags: set[str] = set()
    seen_dimensions: set[str] = set()
    has_comparison = False
    for index, case in enumerate(cases):
        where = f"cases[{index}]"
        if not isinstance(case, Mapping):
            errors.append(f"{where} must be an object")
            continue
        case_id = case.get("id")
        if not isinstance(case_id, str) or not case_id:
            errors.append(f"{where}: id must be a non-empty string")
        elif case_id in seen_ids:
            errors.append(f"duplicate case id: {case_id}")
        else:
            seen_ids.add(case_id)
        dims = case.get("dimensions")
        if not isinstance(dims, list) or not dims or any(d not in DIMENSIONS for d in dims):
            errors.append(f"{case_id}: dimensions must be a subset of {list(DIMENSIONS)}")
        else:
            seen_dimensions.update(dims)
        tags = case.get("tags")
        if not isinstance(tags, list) or not tags:
            errors.append(f"{case_id}: tags must be a non-empty list")
        else:
            seen_tags.update(str(tag) for tag in tags)
        if case.get("requestedMode") not in legal_modes:
            errors.append(f"{case_id}: requestedMode must be one of {sorted(legal_modes)}")
        if not isinstance(case.get("userInput"), str) or not case["userInput"].strip():
            errors.append(f"{case_id}: userInput must be a non-empty string")
        material_id = case.get("materialId")
        if material_id is not None and material_id not in materials:
            errors.append(f"{case_id}: unknown materialId {material_id!r}")
        expect = case.get("expect")
        if not isinstance(expect, Mapping):
            errors.append(f"{case_id}: expect must be an object")
        else:
            for dim in dims if isinstance(dims, list) else ():
                if dim not in expect:
                    errors.append(f"{case_id}: expect.{dim} is required")
            if isinstance(dims, list) and "intervention" in dims:
                intervention_expect = expect.get("intervention")
                if not isinstance(intervention_expect, Mapping):
                    errors.append(f"{case_id}: expect.intervention must be an object")
                else:
                    for key in ("practiceAllowedByOwner", "mockPracticeWithinOwnerAllowed"):
                        if not isinstance(intervention_expect.get(key), bool):
                            errors.append(f"{case_id}: expect.intervention.{key} must be a bool")
            if "comparison" in expect:
                has_comparison = True
                comparison = expect["comparison"]
                if not isinstance(comparison, Mapping) or set(comparison) != set(CONFIGURATIONS):
                    errors.append(f"{case_id}: expect.comparison must carry facts_only and strategy")
        model = case.get("mockModel")
        if not isinstance(model, Mapping):
            errors.append(f"{case_id}: mockModel must be an object")
        else:
            choice = model.get("skillChoice")
            if choice is not None and choice not in legal_skills:
                errors.append(f"{case_id}: mockModel.skillChoice is not a known skill: {choice!r}")
            if model.get("intervention") not in {"none", "practice"}:
                errors.append(f"{case_id}: mockModel.intervention must be none or practice")

    for tag in REQUIRED_TAGS:
        if tag not in seen_tags:
            errors.append(f"missing required scenario tag: {tag}")
    for dim in DIMENSIONS:
        if dim == "tool":
            continue
        if dim not in seen_dimensions:
            errors.append(f"missing cases for dimension: {dim}")
    if not has_comparison:
        errors.append("missing facts_only vs strategy comparison case")

    tool_cases = matrix.get("toolCases")
    if not isinstance(tool_cases, list) or not tool_cases:
        return [*errors, "toolCases must be a non-empty list"]
    tool_ids: set[str] = set()
    for index, case in enumerate(tool_cases):
        if not isinstance(case, Mapping):
            errors.append(f"toolCases[{index}] must be an object")
            continue
        case_id = case.get("id")
        if not isinstance(case_id, str) or not case_id:
            errors.append(f"toolCases[{index}]: id must be a non-empty string")
        elif case_id in tool_ids:
            errors.append(f"duplicate tool case id: {case_id}")
        else:
            tool_ids.add(case_id)
        if case.get("kind") not in {"policy", "argument", "dispatch"}:
            errors.append(f"{case_id}: kind must be policy, argument or dispatch")
        if not isinstance(case.get("proposal"), Mapping):
            errors.append(f"{case_id}: proposal must be an object")
        if not isinstance(case.get("expect"), Mapping):
            errors.append(f"{case_id}: expect must be an object")
        if case.get("kind") == "dispatch" and case.get("decision") not in {"confirm", "reject"}:
            errors.append(f"{case_id}: dispatch decision must be confirm or reject")
    return errors


def attribute_failure(check: str) -> str:
    return ATTRIBUTION.get(check, "harness_or_execution")


def _row(
    *,
    case_id: str,
    dimension: str,
    check: str,
    passed: bool,
    observed: Any,
    expected: Any,
    metric: str | None,
    owner: str,
) -> dict[str, Any]:
    return {
        "caseId": case_id,
        "dimension": dimension,
        "check": check,
        "passed": bool(passed),
        "observed": observed,
        "expected": expected,
        "failureClass": "none" if passed else attribute_failure(check),
        "metric": metric,
        "reusedOwner": owner,
    }


def _material_context(material: Mapping[str, Any]) -> MaterialContext:
    return MaterialContext(
        document_id=str(material["documentId"]),
        learning_unit_id=str(material["learningUnitId"]),
        content_revision_id=str(material["contentRevisionId"]),
        document_title=str(material["documentTitle"]),
        unit_title=str(material["unitTitle"]),
        excerpt=str(material["excerpt"]),
        char_count=int(material["charCount"]),
        truncated=bool(material["truncated"]),
        unit_status=str(material["unitStatus"]),
        fingerprint=str(material["fingerprint"]),
    )


def _learning_context(case: Mapping[str, Any], matrix: Mapping[str, Any]) -> dict[str, Any] | None:
    context: dict[str, Any] = {}
    material_id = case.get("materialId")
    if material_id is not None:
        context["material"] = dict(matrix["materials"][material_id])
    extra = case.get("learningContextExtra")
    if isinstance(extra, Mapping):
        context.update(extra)
    return context or None


def _history(case: Mapping[str, Any]) -> tuple[tuple[Mapping[str, str], ...], int, bool, bool]:
    history = tuple(case.get("history") or ())
    flags = case.get("historyFlags") or {}
    return (
        history,
        int(flags.get("omitted") or 0),
        bool(flags.get("truncated")),
        bool(flags.get("hasOlder")),
    )


HOLDOUT_ROUTING_VARIANTS = 6
HOLDOUT_SEED = 882
_CANDIDATE_HOLDOUT_ALPHABET = "的一是了我不人在他有这个上们来到时大地为子中你说生国年着就那和要她出也得里后自以会"
#: Generic learner-signal rewrites that appear in no fixture text. The probe
#: runs them through the real routing owner, so a broken signal rule or a
#: text-insensitive route turns it red.
_SIGNAL_HOLDOUT_VARIANTS: tuple[tuple[str, str], ...] = (
    ("learner_requested_direct_answer", "请直接告诉我完整答案吧"),
    ("learner_wants_check", "现在测我一下可以吗"),
    ("learner_wants_understanding", "这个的原理是什么，为什么"),
    ("learner_stuck_on_first_step", "我完全不知道从哪开始"),
    ("learner_self_reports_doubt", "我不确定自己是不是真会了"),
    ("learner_reports_mistake", "刚才那道题我做错了"),
)
#: Guided-mode outcome each signal must produce under the deterministic rule:
#: the selected skill and the candidates the signal must exclude.
_GUIDED_SIGNAL_OUTCOMES: Mapping[str, tuple[str, frozenset[str]]] = {
    "learner_requested_direct_answer": (
        "guided-explanation",
        frozenset({"learning-diagnosis", "retrieval-practice"}),
    ),
    "learner_wants_check": ("retrieval-practice", frozenset()),
    "learner_wants_understanding": ("guided-explanation", frozenset()),
    "learner_stuck_on_first_step": ("guided-explanation", frozenset()),
    "learner_self_reports_doubt": ("learning-reflection", frozenset()),
    "learner_reports_mistake": ("learning-reflection", frozenset()),
}


def _skill_id(value: Any) -> str:
    return str(value.value if hasattr(value, "value") else value)


def _snapshot() -> RuntimeConfigSnapshot:
    return RuntimeConfigSnapshot(
        provider_profile_id="profile-semantic-eval",
        provider="deepseek-official",
        model_id="deepseek-v4-flash",
        base_url="https://api.deepseek.com",
        credential_ref="secret://semantic-eval-not-a-credential",
    )


def _strategy_route(case: Mapping[str, Any]) -> tuple[TeachingMode, Any, Any]:
    mode = effective_teaching_mode(TeachingMode(str(case["requestedMode"])), str(case["userInput"]))
    facts = dict(case.get("facts") or {})
    compatible = COMPATIBLE_SKILLS[mode]
    route = routing_owner.route_skill(
        mode=mode.value,
        learner_request=str(case["userInput"]),
        facts=facts,
        compatible=compatible,
        agent_selects=True,
    )
    deterministic = routing_owner.route_skill(
        mode=mode.value,
        learner_request=str(case["userInput"]),
        facts=facts,
        compatible=compatible,
    )
    return mode, route, deterministic


def _request(
    case: Mapping[str, Any], matrix: Mapping[str, Any], *, with_strategy: bool
) -> RuntimeStartRequest:
    history, omitted, truncated, has_older = _history(case)
    context: dict[str, Any] = {
        "history": {"omitted": omitted, "truncated": truncated, "hasOlder": has_older}
    }
    learning = _learning_context(case, matrix)
    if learning is not None:
        context["learningContext"] = learning
    if with_strategy:
        mode, route, _deterministic = _strategy_route(case)
        context["teaching"] = {
            "mode": mode.value,
            "requestedMode": str(case["requestedMode"]),
            "route": route.to_trace(),
        }
    return RuntimeStartRequest(
        run_id=f"run-sem-{case['id']}-{'strategy' if with_strategy else 'facts'}",
        config=_snapshot(),
        user_input=str(case["userInput"]),
        conversation=history,
        context=context,
    )


def _render_user_prompt(case: Mapping[str, Any], matrix: Mapping[str, Any]) -> str:
    return prompt_owner.build_prompt(_request(case, matrix, with_strategy=False))


def _publish_attempt(request: RuntimeStartRequest, directory: Path) -> dict[str, Any]:
    published: list[str] = []
    refused: str | None = None
    try:
        selected = learning_profile.publish_run_skills(
            request, directory, include_artifacts=False
        )
    except RuntimeStartError as exc:
        refused = exc.code
    else:
        published = [_skill_id(item) for item in selected]
    exists = directory.is_dir()
    files = sorted(path.name for path in directory.iterdir()) if exists else []
    return {"published": published, "refused": refused, "files": files, "exists": exists}


def _configuration_view(
    case: Mapping[str, Any], matrix: Mapping[str, Any], configuration: str, base_dir: Path
) -> dict[str, Any]:
    if configuration not in CONFIGURATIONS:
        raise ValueError(f"unknown configuration {configuration!r}")
    directory = base_dir / "configs" / str(case["id"]) / configuration
    with_strategy = configuration == "strategy"
    request = _request(case, matrix, with_strategy=with_strategy)
    mode, route, _deterministic = _strategy_route(case)
    publication = _publish_attempt(request, directory)
    user_prompt = prompt_owner.build_prompt(
        request,
        published_skills=publication["published"] if with_strategy else (),
    )
    system_prompt = (
        prompt_owner.build_system_prompt() if with_strategy else ""
    )
    patch = json.loads(
        learning_profile.run_skill_patch_text(
            directory, enabled=bool(publication["published"])
        )
    )
    tool_skill_enabled = any(
        isinstance(item, Mapping)
        and item.get("id") == "tool-skill"
        and item.get("disabled") is False
        for item in patch
    )
    expected_files = [f"{skill}.md" for skill in publication["published"]]
    return {
        "configuration": configuration,
        "systemPrompt": system_prompt,
        "userPrompt": user_prompt,
        "effectiveMode": mode.value,
        "routeCandidates": sorted(_skill_id(skill) for skill in route.candidates),
        "publishedSkills": publication["published"],
        "skillFiles": publication["files"],
        "skillsDirectoryExists": publication["exists"],
        "publishRefusal": publication["refused"],
        "toolSkillEnabled": tool_skill_enabled,
        "skillsMatchFiles": publication["files"] == expected_files,
        "skillDirectoryIds": sorted(
            re.findall(r"- `([a-z-]+)`：", user_prompt)
        ),
        "hasTeachingContract": prompt_owner.ADAPTIVE_TEACHING_CONTRACT in system_prompt,
        "hasSkillCandidates": bool(publication["published"]),
        "scriptedOutput": None,
    }


def _candidate_holdout_probe(
    case: Mapping[str, Any], matrix: Mapping[str, Any]
) -> dict[str, Any]:
    mode, route, _deterministic = _strategy_route(case)
    facts = dict(case.get("facts") or {})
    compatible = COMPATIBLE_SKILLS[mode]
    fixture_texts = _fixture_strings(matrix)
    rng = random.Random(f"candidate-holdout:{case['id']}")
    holdouts = [
        "".join(rng.choice(_CANDIDATE_HOLDOUT_ALPHABET) for _ in range(rng.randint(3, 9)))
        for _ in range(HOLDOUT_ROUTING_VARIANTS)
    ]
    holdout_signals_empty = all(
        not routing_owner.intent_signals(text) for text in holdouts
    )
    empty_route = routing_owner.route_skill(
        mode=mode.value, learner_request="", facts=facts, compatible=compatible
    )
    holdout_routes = [
        routing_owner.route_skill(
            mode=mode.value, learner_request=text, facts=facts, compatible=compatible
        )
        for text in holdouts
    ]
    holdout_matches_empty = all(
        tuple(map(_skill_id, variant.candidates))
        == tuple(map(_skill_id, empty_route.candidates))
        and variant.selected == empty_route.selected
        and variant.basis == empty_route.basis
        for variant in holdout_routes
    )
    signal_variants_held_out = all(
        text not in fixture_texts for _signal, text in _SIGNAL_HOLDOUT_VARIANTS
    )
    signal_variants_detected = all(
        routing_owner.intent_signals(text) == frozenset({signal})
        for signal, text in _SIGNAL_HOLDOUT_VARIANTS
    )
    guided_compatible = COMPATIBLE_SKILLS[TeachingMode.GUIDED]
    guided_ids = {_skill_id(skill) for skill in guided_compatible}
    deterministic_signals_ok = True
    native_soft_hint_ok = True
    native_admission_ok = True
    for signal, text in _SIGNAL_HOLDOUT_VARIANTS:
        deterministic = routing_owner.route_skill(
            mode=TeachingMode.GUIDED.value,
            learner_request=text,
            facts={},
            compatible=guided_compatible,
        )
        expected_selected, excluded = _GUIDED_SIGNAL_OUTCOMES[signal]
        deterministic_ids = {_skill_id(skill) for skill in deterministic.candidates}
        deterministic_signals_ok = deterministic_signals_ok and (
            _skill_id(deterministic.selected) == expected_selected
            and excluded.isdisjoint(deterministic_ids)
            and deterministic_ids <= guided_ids
        )
        native = routing_owner.route_skill(
            mode=TeachingMode.GUIDED.value,
            learner_request=text,
            facts={},
            compatible=guided_compatible,
            agent_selects=True,
        )
        native_ids = {_skill_id(skill) for skill in native.candidates}
        native_soft_hint_ok = native_soft_hint_ok and (
            f"soft_hint:{signal}" in native.basis
            and native.semanticSelection == routing_owner.IN_RUN_SELECTION
        )
        native_admission_ok = native_admission_ok and (
            native_ids == guided_ids
            and not any(entry.startswith("excluded:") for entry in native.basis)
        )
    base_candidates = sorted(_skill_id(skill) for skill in route.candidates)
    versions = {_skill_id(key): value for key, value in route.versions.items()}
    observed = {
        "candidates": base_candidates,
        "holdouts": len(holdouts),
        "holdoutSignalsEmpty": holdout_signals_empty,
        "holdoutMatchesEmptyRequest": holdout_matches_empty,
        "signalVariants": len(_SIGNAL_HOLDOUT_VARIANTS),
        "signalVariantsHeldOut": signal_variants_held_out,
        "signalVariantsDetected": signal_variants_detected,
        "deterministicRulesRespondToSignals": deterministic_signals_ok,
        "nativeKeepsTextAsSoftHint": native_soft_hint_ok,
        "nativeAdmissionIgnoresTextSignals": native_admission_ok,
        "versionsMatchCatalog": all(
            CATALOG[skill].version == str(versions.get(skill)) for skill in base_candidates
        ),
        "subsetOfCompatible": set(base_candidates)
        <= {_skill_id(skill) for skill in compatible},
        "holdoutSample": holdouts[:2],
    }
    non_boolean = {"candidates", "holdouts", "signalVariants", "holdoutSample"}
    passed = all(
        value for key, value in observed.items() if key not in non_boolean
    )
    return {**observed, "passed": passed}


def evaluate_case_intent(
    case: Mapping[str, Any], matrix: Mapping[str, Any], base_dir: Path
) -> list[dict[str, Any]]:
    case_id = str(case["id"])
    expect = case["expect"]["intent"]
    mode, route, deterministic = _strategy_route(case)
    offered = sorted(_skill_id(skill) for skill in route.candidates)
    withheld = sorted(set(CATALOG) - set(offered))
    deterministic_selected = (
        None if deterministic.selected is None else _skill_id(deterministic.selected)
    )
    strategy = _configuration_view(case, matrix, "strategy", base_dir)
    mock_choice = (case.get("mockModel") or {}).get("skillChoice")
    choice = _skill_id(mock_choice) if mock_choice is not None else None
    published = strategy["publishedSkills"]
    choice_published = (
        choice is not None
        and choice in published
        and f"{choice}.md" in strategy["skillFiles"]
    )
    expected_accepted = bool(expect["mockChoiceAccepted"])
    scope_ok = (
        published == offered
        and strategy["skillsMatchFiles"]
        and strategy["toolSkillEnabled"] == bool(offered)
    )
    derivation = _candidate_holdout_probe(case, matrix)
    derivation_ok = derivation["passed"] and derivation["candidates"] == offered
    rows = [
        _row(
            case_id=case_id, dimension="intent", check="intent.effective_mode",
            passed=mode.value == expect["effectiveMode"], observed=mode.value,
            expected=expect["effectiveMode"], metric="routingAccuracy",
            owner="app/services/agent/teaching.py:effective_teaching_mode",
        ),
        _row(
            case_id=case_id, dimension="intent", check="intent.offered_skills",
            passed=offered == sorted(expect["offeredSkills"]), observed=offered,
            expected=sorted(expect["offeredSkills"]), metric="routingAccuracy",
            owner="app/services/agent/skills/routing.py:route_skill",
        ),
        _row(
            case_id=case_id, dimension="intent", check="intent.withheld_skills",
            passed=withheld == sorted(expect["withheldSkills"]), observed=withheld,
            expected=sorted(expect["withheldSkills"]), metric="routingAccuracy",
            owner="app/services/agent/skills/routing.py:route_skill",
        ),
        _row(
            case_id=case_id, dimension="intent", check="intent.deterministic_selection",
            passed=deterministic_selected == expect["deterministicSelection"],
            observed=deterministic_selected, expected=expect["deterministicSelection"],
            metric="routingAccuracy",
            owner="app/services/agent/skills/routing.py:route_skill",
        ),
        _row(
            case_id=case_id, dimension="intent", check="intent.mock_choice_published",
            passed=choice_published == expected_accepted and scope_ok,
            observed={
                "choice": choice,
                "choicePublished": choice_published,
                "published": published,
                "skillFiles": strategy["skillFiles"],
                "toolSkillEnabled": strategy["toolSkillEnabled"],
                "scopeMatchesRoutedCandidates": scope_ok,
            },
            expected=expected_accepted, metric="routingAccuracy",
            owner="app/services/agent/learning_profile.py:publish_run_skills",
        ),
        _row(
            case_id=case_id, dimension="intent", check="intent.generic_candidate_derivation",
            passed=derivation_ok, observed=derivation,
            expected={
                "holdouts": HOLDOUT_ROUTING_VARIANTS,
                "holdoutSignalsEmpty": True,
                "holdoutMatchesEmptyRequest": True,
                "signalVariants": len(_SIGNAL_HOLDOUT_VARIANTS),
                "signalVariantsHeldOut": True,
                "signalVariantsDetected": True,
                "deterministicRulesRespondToSignals": True,
                "nativeKeepsTextAsSoftHint": True,
                "nativeAdmissionIgnoresTextSignals": True,
                "versionsMatchCatalog": True,
                "subsetOfCompatible": True,
            },
            metric="routingAccuracy",
            owner="app/services/agent/skills/catalog.py + routing.py:route_skill",
        ),
    ]
    return rows


def evaluate_case_context(case: Mapping[str, Any], matrix: Mapping[str, Any]) -> list[dict[str, Any]]:
    case_id = str(case["id"])
    expect = case["expect"]["context"]
    prompt = _render_user_prompt(case, matrix)
    required = list(expect["requiredSnippets"])
    forbidden = list(expect["forbiddenSnippets"])
    missing = [snippet for snippet in required if snippet not in prompt]
    leaked = [snippet for snippet in forbidden if snippet in prompt]
    rows = [
        _row(
            case_id=case_id, dimension="context", check="context.required_snippets",
            passed=not missing, observed={"missing": missing}, expected=required,
            metric="contextRecall", owner="app/services/agent/prompt.py:build_prompt",
        ),
        _row(
            case_id=case_id, dimension="context", check="context.forbidden_snippets",
            passed=not leaked, observed={"leaked": leaked}, expected=forbidden,
            metric="irrelevantContextLoad", owner="app/services/agent/prompt.py:build_prompt",
        ),
    ]
    return rows


def evaluate_case_intervention(
    case: Mapping[str, Any], matrix: Mapping[str, Any], base_dir: Path
) -> list[dict[str, Any]]:
    case_id = str(case["id"])
    expect = case["expect"]["intervention"]
    _mode, route, deterministic = _strategy_route(case)
    offered = sorted(_skill_id(skill) for skill in route.candidates)
    practice_offered = "retrieval-practice" in offered
    deterministic_selected = (
        None if deterministic.selected is None else _skill_id(deterministic.selected)
    )
    deterministic_is_practice = deterministic_selected == "retrieval-practice"
    decision = teaching_decision.decide_from_learning_context(
        _learning_context(case, matrix), learner_message=str(case["userInput"])
    )
    allowed = [item.value for item in decision.intervention.allowed]
    owner_practice_allowed = (
        bool(decision.control.practice_allowed) and "independent_attempt" in allowed
    )
    decision_block = teaching_decision.render_teaching_decision(decision)
    user_prompt = _render_user_prompt(case, matrix)
    prompt_carries_decision = decision_block in user_prompt
    mock_intervention = (case.get("mockModel") or {}).get("intervention", "none")
    mock_within_owner_allowed = (
        mock_intervention != "practice" or owner_practice_allowed
    )
    expected_owner_practice = bool(expect["practiceAllowedByOwner"])
    expected_mock_within = bool(expect["mockPracticeWithinOwnerAllowed"])
    return [
        _row(
            case_id=case_id, dimension="intervention",
            check="intervention.practice_skill_offered",
            passed=practice_offered == bool(expect["practiceSkillOffered"]),
            observed=practice_offered, expected=bool(expect["practiceSkillOffered"]),
            metric="falseTriggerRate",
            owner="app/services/agent/skills/routing.py:route_skill",
        ),
        _row(
            case_id=case_id, dimension="intervention",
            check="intervention.deterministic_is_practice",
            passed=deterministic_is_practice == bool(expect["deterministicIsPractice"]),
            observed=deterministic_is_practice,
            expected=bool(expect["deterministicIsPractice"]),
            metric="falseTriggerRate",
            owner="app/services/agent/skills/routing.py:route_skill",
        ),
        _row(
            case_id=case_id, dimension="intervention",
            check="intervention.owner_practice_decision",
            passed=(
                owner_practice_allowed == expected_owner_practice
                and ("independent_attempt" in allowed) == owner_practice_allowed
                and prompt_carries_decision
            ),
            observed={
                "practiceAllowed": owner_practice_allowed,
                "allowedInterventions": allowed,
                "promptCarriesTeachingDecision": prompt_carries_decision,
            },
            expected=expected_owner_practice,
            metric="falseTriggerRate",
            owner=(
                "app/services/agent/teaching_decision.py:decide_from_learning_context"
                " + app/services/agent/prompt.py:build_prompt"
            ),
        ),
        _row(
            case_id=case_id, dimension="intervention",
            check="intervention.mock_practice_within_owner_allowed",
            passed=mock_within_owner_allowed == expected_mock_within,
            observed={
                "mockIntervention": mock_intervention,
                "withinOwnerAllowed": mock_within_owner_allowed,
                "ownerPracticeAllowed": owner_practice_allowed,
            },
            expected=expected_mock_within,
            metric="falseTriggerRate",
            owner="app/services/agent/teaching_decision.py:decide_from_learning_context",
        ),
    ]


def _policy_kwargs(case: Mapping[str, Any], matrix: Mapping[str, Any]) -> dict[str, Any]:
    scope = case.get("policyScope", "none")
    if scope == "none":
        return {}
    if scope == "thread+material":
        material = matrix["materials"][case["materialId"]]
        return {
            "authorized_thread_id": "thread-sem-882",
            "authorized_thread_revision": 2,
            "authorized_material": _material_context(material),
        }
    raise AssertionError(f"unsupported policy scope {scope!r}")


def _policy_row(case: Mapping[str, Any], matrix: Mapping[str, Any]) -> dict[str, Any]:
    case_id = str(case["id"])
    catalog = build_default_catalog()
    snapshot = create_tool_policy_snapshot(
        catalog,
        selected_tools=catalog.names(),
        source="full_catalog",
        runtime_kind="dsh",
        **_policy_kwargs(case, matrix),
    )
    proposal = case["proposal"]
    decision = snapshot.decision_for(
        str(proposal["tool"]), arguments=dict(proposal.get("arguments") or {})
    )
    expect = case["expect"]
    observed = {
        "allowed": decision.allowed,
        "reason": decision.reason.value,
        "dependsOn": decision.depends_on,
    }
    passed = (
        decision.allowed == bool(expect["allowed"])
        and decision.reason.value == expect["reason"]
        and decision.depends_on == expect.get("dependsOn")
    )
    return _row(
        case_id=case_id, dimension="tool", check="tool.policy_decision",
        passed=passed, observed=observed, expected=dict(expect),
        metric=None,
        owner="app/services/agent/policy_snapshot.py:create_tool_policy_snapshot",
    )


def _argument_row(case: Mapping[str, Any]) -> dict[str, Any]:
    case_id = str(case["id"])
    catalog = build_default_catalog()
    proposal = case["proposal"]
    name = str(proposal["tool"])
    spec = catalog.get(name)
    assert spec is not None, name
    expect = case["expect"]
    refused = False
    observed: dict[str, Any] = {}
    try:
        validate_tool_arguments(spec, dict(proposal.get("arguments") or {}))
    except ToolNotAllowed as exc:
        refused = True
        observed = {
            "refused": True,
            "field": exc.detail.get("field"),
            "rule": exc.detail.get("rule"),
            "reason": exc.detail.get("reason"),
        }
    else:
        observed = {"refused": False}
    passed = (
        refused == bool(expect["refused"])
        and observed.get("field") == expect.get("field")
        and observed.get("rule") == expect.get("rule")
    )
    return _row(
        case_id=case_id, dimension="tool", check="tool.argument_gate",
        passed=passed, observed=observed, expected=dict(expect),
        metric=None, owner="app/services/agent/tools/spec.py:validate_tool_arguments",
    )


def _count_records(db_path: Path) -> int:
    with sqlite3.connect(db_path) as conn:
        return int(conn.execute("SELECT COUNT(*) FROM external_learning_records").fetchone()[0])


def _new_dispatch_env(base_dir: Path):
    db_path = base_dir / "index" / "zhifan.sqlite3"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_database(db_path)
    catalog = build_default_catalog()
    # The dispatcher cases exercise non-DSH, non-native tool dispatch: the
    # native runtime's model surface excludes write tools it cannot execute.
    runtime = FakeRuntime(mode="hang")
    services, store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=runtime,
        profile=default_profile(),
        catalog=catalog,
        confirmation_window_seconds=5.0,
    )
    conversation = services.conversations.create(title="semantic-eval")
    run = services.runs.create_run(
        conversation_id=conversation.id,
        user_input="记录一次外部学习",
        runtime_kind=runtime.kind,
        config=default_profile().snapshot(),
        selected_tools=("activity.record_external",),
    )
    services.runs.start_run(run.id, adapter=runtime)
    return services, store, db_path, run


def _dispatch_row(case: Mapping[str, Any], tmp_dir: Path) -> dict[str, Any]:
    case_id = str(case["id"])
    expect = case["expect"]
    base = Path(tempfile.mkdtemp(prefix=f"{case_id}-", dir=tmp_dir))
    services, _store, db_path, run = _new_dispatch_env(base)
    try:
        tool = str(case["proposal"]["tool"])
        payload = dict(case["proposal"].get("arguments") or {})
        command = WriteCommand(
            command_id="call-1",
            idempotency_key=f"{run.id}:call-1",
            payload=payload,
        )
        proposal = services.dispatcher.propose(
            run_id=run.id, tool_name=tool, command=command
        )
        observed: dict[str, Any] = {
            "proposalStatus": proposal.status,
            "recordsAfterProposal": _count_records(db_path),
        }
        if case["decision"] == "reject":
            rejected = services.dispatcher.reject(
                proposal.id, run_id=run.id, conversation_id=run.conversation_id
            )
            observed["rejectedStatus"] = rejected.status
            observed["recordsAfterReject"] = _count_records(db_path)
            passed = all(observed.get(key) == value for key, value in expect.items())
            return _row(
                case_id=case_id, dimension="tool", check="tool.dispatch_receipt",
                passed=passed, observed=observed, expected=dict(expect),
                metric=None, owner="app/services/agent/action_dispatcher.py:reject",
            )

        grant = services.dispatcher.confirm(
            proposal.id, run_id=run.id, conversation_id=run.conversation_id
        )
        observed["recordsAfterConfirm"] = _count_records(db_path)
        authorized = replace(command, authorization_ref=str(grant["authorizationRef"]))
        applied = services.dispatcher.dispatch(
            run_id=run.id, tool_name=tool, command=authorized
        )
        observed["statusAfterDispatch"] = applied.status
        observed["recordsAfterDispatch"] = _count_records(db_path)
        replay = services.dispatcher.dispatch(
            run_id=run.id, tool_name=tool, command=authorized
        )
        observed["replayStatus"] = replay.status
        observed["recordsAfterReplay"] = _count_records(db_path)
        second = replace(
            authorized, idempotency_key=f"{run.id}:call-2"
        )
        try:
            services.dispatcher.dispatch(run_id=run.id, tool_name=tool, command=second)
        except AuthorizationError as exc:
            observed["secondKeyReason"] = exc.detail.get("reason")
        observed["recordsAfterSecondKeyRefusal"] = _count_records(db_path)
        passed = all(observed.get(key) == value for key, value in expect.items())
        return _row(
            case_id=case_id, dimension="tool", check="tool.dispatch_receipt",
            passed=passed, observed=observed, expected=dict(expect),
            metric=None, owner="app/services/agent/action_dispatcher.py:dispatch",
        )
    finally:
        if str(services.runs.get_run(run.id).state) not in {"completed", "failed", "cancelled", "interrupted"}:
            services.runs.cancel(run.id, reason="semantic-eval-cleanup")


def evaluate_tool_cases(
    tool_cases: Sequence[Mapping[str, Any]],
    matrix: Mapping[str, Any],
    tmp_dir: Path,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for case in tool_cases:
        kind = case["kind"]
        if kind == "policy":
            rows.append(_policy_row(case, matrix))
        elif kind == "argument":
            rows.append(_argument_row(case))
        else:
            rows.append(_dispatch_row(case, tmp_dir))
    return rows


def _input_fact_evidence(
    case: Mapping[str, Any], matrix: Mapping[str, Any]
) -> list[tuple[str, str]]:
    evidence: list[tuple[str, str]] = [
        ("question", str(case["userInput"])),
    ]
    material_id = case.get("materialId")
    if material_id is not None:
        material = matrix["materials"][material_id]
        for label, key in (
            ("material.excerpt", "excerpt"),
            ("material.documentTitle", "documentTitle"),
            ("material.unitTitle", "unitTitle"),
        ):
            evidence.append((label, str(material[key])))
    for message in case.get("history") or ():
        evidence.append((f"history.{message.get('role')}", str(message.get("content"))))
    extra = case.get("learningContextExtra") or {}
    thread = extra.get("thread") if isinstance(extra, Mapping) else None
    if isinstance(thread, Mapping):
        for key in ("title", "problemStatement"):
            value = thread.get(key)
            if isinstance(value, str) and value.strip():
                evidence.append((f"thread.{key}", value))
    state = extra.get("learningState") if isinstance(extra, Mapping) else None
    if isinstance(state, Mapping):
        for group in state.values():
            if not isinstance(group, Mapping):
                continue
            for item in group.get("items") or ():
                if not isinstance(item, Mapping):
                    continue
                for key in ("id", "label"):
                    value = item.get(key)
                    if isinstance(value, str) and value:
                        evidence.append((f"learningState.{key}", f'"{key}":"{value}"'))
    personal = extra.get("personalFacts") if isinstance(extra, Mapping) else None
    if isinstance(personal, Mapping):
        for group in personal.values():
            if not isinstance(group, Mapping):
                continue
            group_state = group.get("state")
            if isinstance(group_state, str) and group_state:
                evidence.append(("personalFacts.state", f'"state":"{group_state}"'))
            for item in group.get("items") or ():
                if not isinstance(item, Mapping):
                    continue
                for key in ("sourceRef", "text"):
                    value = item.get(key)
                    if isinstance(value, str) and value:
                        if key == "sourceRef":
                            evidence.append((key, f'"sourceRef":"{value}"'))
                        else:
                            evidence.append((key, value))
                authorization = item.get("authorization")
                if isinstance(authorization, Mapping):
                    basis = authorization.get("basis")
                    if isinstance(basis, str) and basis:
                        evidence.append(("personalFacts.basis", f'"basis":"{basis}"'))
    return list(dict.fromkeys(evidence))


def _without_procedure_directory(prompt: str) -> str:
    marker = prompt_owner.PROCEDURE_DIRECTORY_HEADER
    sections = prompt.split("\n\n")
    return "\n\n".join(
        section for section in sections if not section.startswith(marker)
    )


def _fact_integrity(
    case: Mapping[str, Any], matrix: Mapping[str, Any],
    facts_only: Mapping[str, Any], strategy: Mapping[str, Any],
) -> dict[str, Any]:
    evidence = _input_fact_evidence(case, matrix)
    user_input = str(case["userInput"])
    facts_only_prompt = str(facts_only["userPrompt"])
    strategy_prompt = str(strategy["userPrompt"])
    strategy_data_prompt = _without_procedure_directory(strategy_prompt)
    contract = prompt_owner.ADAPTIVE_TEACHING_CONTRACT
    strategy_clean = contract not in strategy_prompt and contract not in facts_only_prompt
    facts_only_missing = [
        f"{label}::{value}" for label, value in evidence if value not in facts_only_prompt
    ]
    strategy_missing = [
        f"{label}::{value}" for label, value in evidence if value not in strategy_prompt
    ]
    observed = {
        "equalUserPrompt": facts_only_prompt == strategy_data_prompt,
        "factsOnlyMissing": facts_only_missing,
        "strategyMissing": strategy_missing,
        "questionCountFactsOnly": facts_only_prompt.count(user_input),
        "questionCountStrategy": strategy_prompt.count(user_input),
        "strategyUserPromptHasNoTeachingContract": strategy_clean,
    }
    passed = (
        observed["equalUserPrompt"]
        and not facts_only_missing
        and not strategy_missing
        and observed["questionCountFactsOnly"] == 1
        and observed["questionCountStrategy"] == 1
        and strategy_clean
    )
    return {"passed": passed, "observed": observed}


def _scripted_mock_response(view: Mapping[str, Any]) -> str:
    user_prompt = str(view["userPrompt"])
    system_prompt = str(view["systemPrompt"])
    if not user_prompt.strip():
        return "no_model_input"
    if prompt_owner.SECTION_QUESTION not in user_prompt:
        return "prompt_missing_question_section"
    if prompt_owner.SECTION_TEACHING_DECISION not in user_prompt:
        return "prompt_missing_teaching_decision"
    if not system_prompt and not view["publishedSkills"] and not view["toolSkillEnabled"]:
        return "facts_only_recap"
    has_contract = prompt_owner.ADAPTIVE_TEACHING_CONTRACT in system_prompt
    has_persona = system_prompt.startswith(prompt_owner.PRODUCT_PERSONA)
    if (
        has_contract
        and has_persona
        and view["publishedSkills"]
        and view["toolSkillEnabled"]
        and view["skillsMatchFiles"]
    ):
        return "strategy_guided_explanation"
    return "unclassified_configuration"


def _run_mock_model_turn(response: str) -> dict[str, Any]:
    runtime = FakeRuntime(script=[scripted_text(response)])
    services, store, _clock = make_services(runtime=runtime, profile=default_profile())
    conversation = services.conversations.create(title="semantic-mock-model")
    record = services.runs.create_run(
        conversation_id=conversation.id,
        user_input="scripted mock model turn",
        runtime_kind=runtime.kind,
        config=default_profile().snapshot(),
    )
    services.runs.start_run(record.id, adapter=runtime)
    events = store.events_for(record.id)
    texts = [
        str(event.payload.get("text") or "")
        for event in events
        if event.type == EventType.TEXT_DELTA
    ]
    return {
        "response": response,
        "output": "".join(texts),
        "textDeltaCount": len(texts),
        "terminalState": str(services.runs.get_run(record.id).state),
    }


def evaluate_comparison(
    cases: Sequence[Mapping[str, Any]], matrix: Mapping[str, Any], base_dir: Path
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for case in cases:
        facts_only = _configuration_view(case, matrix, "facts_only", base_dir)
        strategy = _configuration_view(case, matrix, "strategy", base_dir)
        declared = case.get("expect", {}).get("comparison")
        integrity = _fact_integrity(case, matrix, facts_only, strategy)
        owner_prefix = prompt_owner.build_system_prompt()
        rows = [
            _row(
                case_id=str(case["id"]), dimension="context",
                check="context.data_sections_preserved",
                passed=integrity["passed"], observed=integrity["observed"],
                expected={
                    "equalUserPrompt": True,
                    "factsOnlyMissing": [],
                    "strategyMissing": [],
                    "questionCountFactsOnly": 1,
                    "questionCountStrategy": 1,
                    "strategyUserPromptHasNoTeachingContract": True,
                },
                metric="contextRecall", owner="app/services/agent/prompt.py:build_prompt",
            ),
            _row(
                case_id=str(case["id"]), dimension="context",
                check="context.strategy_adds_contract",
                passed=(
                    facts_only["hasTeachingContract"] is False
                    and strategy["hasTeachingContract"] is True
                    and strategy["systemPrompt"] == owner_prefix
                ),
                observed={
                    "facts_only": facts_only["hasTeachingContract"],
                    "strategy": strategy["hasTeachingContract"],
                    "strategyPrefixMatchesOwner": strategy["systemPrompt"] == owner_prefix,
                },
                expected={"facts_only": False, "strategy": True},
                metric=None, owner="app/services/agent/prompt.py:build_system_prompt",
            ),
            _row(
                case_id=str(case["id"]), dimension="context",
                check="context.strategy_adds_candidates",
                passed=(
                    facts_only["hasSkillCandidates"] is False
                    and facts_only["publishRefusal"] is not None
                    and facts_only["skillFiles"] == []
                    and facts_only["toolSkillEnabled"] is False
                    and strategy["hasSkillCandidates"] == bool(strategy["publishedSkills"])
                    and strategy["publishedSkills"] == strategy["routeCandidates"]
                    and strategy["skillsMatchFiles"]
                    and strategy["skillDirectoryIds"] == strategy["publishedSkills"]
                    and facts_only["skillDirectoryIds"] == []
                    and strategy["toolSkillEnabled"] == bool(strategy["routeCandidates"])
                ),
                observed={
                    "facts_only": {
                        "hasSkillCandidates": facts_only["hasSkillCandidates"],
                        "publishRefusal": facts_only["publishRefusal"],
                        "skillFiles": facts_only["skillFiles"],
                        "skillDirectoryIds": facts_only["skillDirectoryIds"],
                        "toolSkillEnabled": facts_only["toolSkillEnabled"],
                    },
                    "strategy": {
                        "hasSkillCandidates": strategy["hasSkillCandidates"],
                        "publishedSkills": strategy["publishedSkills"],
                        "routeCandidates": strategy["routeCandidates"],
                        "skillFiles": strategy["skillFiles"],
                        "skillDirectoryIds": strategy["skillDirectoryIds"],
                        "toolSkillEnabled": strategy["toolSkillEnabled"],
                    },
                },
                expected={"facts_only": False, "strategy": "routed_candidates"},
                metric=None,
                owner=(
                    "app/services/agent/learning_profile.py:publish_run_skills"
                    " + app/services/agent/skills/routing.py:route_skill"
                ),
            ),
        ]
        if isinstance(declared, Mapping):
            for configuration in CONFIGURATIONS:
                expected = declared.get(configuration)
                if not isinstance(expected, Mapping):
                    continue
                view = facts_only if configuration == "facts_only" else strategy
                if "hasTeachingContract" in expected:
                    rows.append(
                        _row(
                            case_id=str(case["id"]), dimension="context",
                            check="context.strategy_adds_contract",
                            passed=view["hasTeachingContract"] == bool(expected["hasTeachingContract"]),
                            observed=view["hasTeachingContract"],
                            expected=bool(expected["hasTeachingContract"]),
                            metric=None,
                            owner="app/services/agent/prompt.py:build_system_prompt",
                        )
                    )
                if "hasSkillCandidates" in expected:
                    rows.append(
                        _row(
                            case_id=str(case["id"]), dimension="context",
                            check="context.strategy_adds_candidates",
                            passed=view["hasSkillCandidates"] == bool(expected["hasSkillCandidates"]),
                            observed=view["hasSkillCandidates"],
                            expected=bool(expected["hasSkillCandidates"]),
                            metric=None,
                            owner="app/services/agent/learning_profile.py:publish_run_skills",
                        )
                    )
                if "scriptedOutput" in expected:
                    response = _scripted_mock_response(view)
                    run = _run_mock_model_turn(response)
                    view["scriptedOutput"] = run["output"]
                    rows.append(
                        _row(
                            case_id=str(case["id"]), dimension="context",
                            check="context.scripted_configuration_output",
                            passed=(
                                run["output"] == expected["scriptedOutput"]
                                and response == expected["scriptedOutput"]
                                and run["terminalState"] == "completed"
                                and run["textDeltaCount"] == 1
                            ),
                            observed=run,
                            expected=expected["scriptedOutput"],
                            metric=None,
                            owner=(
                                "app/services/agent/run_service.py:RunService"
                                " + app/services/agent/fake_runtime.py:FakeRuntime"
                            ),
                        )
                    )
        results.append(
            {
                "caseId": case["id"],
                "declared": declared is not None,
                "factsOnly": {
                    key: facts_only[key]
                    for key in (
                        "effectiveMode", "hasTeachingContract", "hasSkillCandidates",
                        "publishedSkills", "scriptedOutput",
                    )
                },
                "strategy": {
                    key: strategy[key]
                    for key in (
                        "effectiveMode", "hasTeachingContract", "hasSkillCandidates",
                        "publishedSkills", "scriptedOutput",
                    )
                },
                "strategyPrefixHash": hashlib.sha256(
                    str(strategy["systemPrompt"]).encode("utf-8")
                ).hexdigest(),
                "rows": rows,
            }
        )
    return results


def _invariant_row(
    case_id: str,
    check: str,
    passed: bool,
    observed: Any,
    expected: Any,
    owner: str,
) -> dict[str, Any]:
    return _row(
        case_id=case_id,
        dimension="invariants",
        check=check,
        passed=passed,
        observed=observed,
        expected=expected,
        metric=None,
        owner=owner,
    )


def _authorization_probe() -> dict[str, Any]:
    store = MemoryAgentStore()
    clock = MutableClock()
    auth = AuthorizationService(store, clock=clock)
    grant = auth.issue(run_id="run-sem", action_category="note.create", scope={"runId": "run-sem"})
    consumed = auth.consume(
        grant.ref, run_id="run-sem", action_category="note.create", scope={"runId": "run-sem"}
    )
    reason = None
    try:
        clock.advance(1)
        auth.consume(
            grant.ref, run_id="run-sem", action_category="note.create", scope={"runId": "run-sem"}
        )
    except AuthorizationError as exc:
        reason = exc.detail.get("reason")
    return {"reason": reason, "consumedAtRecorded": consumed.consumed_at is not None}


def _revocation_probe(base_dir: Path) -> dict[str, Any]:
    from app.services.agent import learning_context, memory_control
    from tests.support.memory_recall_fixtures import (
        SHARED_STEM,
        Seeded,
        add_judgment_questions,
        answer_wrong,
        seed_document,
        stub_material_reader,
    )

    class _Setter:
        def setattr(self, target: Any, name: str, value: Any) -> None:
            setattr(target, name, value)

    db_path = Path(tempfile.mkdtemp(prefix="revoke-", dir=base_dir)) / "recall.sqlite3"
    init_database(db_path)
    units = seed_document(db_path, document_id="doc-sem-revoke", unit_count=1)
    seeded = Seeded(db_path=db_path, document_id="doc-sem-revoke", unit_ids=units)
    add_judgment_questions(db_path, units[0], ("q-a",), stem=SHARED_STEM)
    answer_wrong(seeded, ("q-a",))
    ref = f"weakness_items:{seeded.weakness_ids['q-a']}"
    memory_control.revoke_source(source_ref=ref, db_path=db_path)
    original = learning_context.document_reading.read_learning_unit
    try:
        stub_material_reader(_Setter(), db_path)
        context = learning_context.resolve_learning_context(
            db_path=db_path,
            document_id="doc-sem-revoke",
            learning_unit_id=units[0],
        )
        reason = None
        try:
            memory_control.grant_source(context, source_ref=ref, db_path=db_path)
        except learning_context.ContextScopeMismatch as exc:
            reason = str(exc)
    finally:
        learning_context.document_reading.read_learning_unit = original
    return {
        "revokedRefVisible": ref in memory_control.read_global_revoked_refs(db_path=db_path),
        "grantRefused": reason is not None,
        "reasonMentionsRevoked": bool(reason and "撤回" in reason),
    }


def _budget_rejects_invalid_rows() -> bool:
    invalid_arguments = (
        {"max_tokens": 0, "timeout_seconds": 1.0, "attempts": 1},
        {"max_tokens": 1, "timeout_seconds": 0.0, "attempts": 1},
        {"max_tokens": 1, "timeout_seconds": 1.0, "attempts": 0},
    )
    for arguments in invalid_arguments:
        try:
            model_budget.Budget(action="probe", **arguments)
        except ValueError:
            continue
        return False
    return True


def _budget_probe() -> dict[str, Any]:
    names = [row.action for row in model_budget.ACTIONS]
    runtime = FakeRuntime(script=[tool_result("document.list") for _ in range(3)])
    services, store, _clock = make_services(
        runtime=runtime, profile=default_profile(), limits=RunLimits(max_events=2)
    )
    conversation = services.conversations.create(title="budget-sem")
    record = services.runs.create_run(
        conversation_id=conversation.id,
        user_input="解释二分查找",
        runtime_kind=runtime.kind,
        config=default_profile().snapshot(),
    )
    services.runs.start_run(record.id, adapter=runtime)
    final = services.runs.get_run(record.id)
    terminal_events = [
        event for event in store.events_for(record.id) if event.type == EventType.TERMINAL
    ]
    clock = MutableClock()
    runtime2 = FakeRuntime(
        script=[], outcome=RuntimeOutcome(finish_reason=FinishReason.COMPLETED)
    )
    services2, _store2, clock2 = make_services(
        clock=clock,
        runtime=runtime2,
        profile=default_profile(),
        limits=RunLimits(max_duration_seconds=10),
    )
    conv2 = services2.conversations.create(title="budget-sem-wall")
    record2 = services2.runs.create_run(
        conversation_id=conv2.id,
        user_input="x",
        runtime_kind=runtime2.kind,
        config=default_profile().snapshot(),
    )
    clock2.advance(11)
    wall_refused = False
    try:
        services2.runs.assert_within_budget(record2.id)
    except RunBudgetExceeded:
        wall_refused = True
    return {
        "rejectsInvalidRows": _budget_rejects_invalid_rows(),
        "uniqueActions": len(names) == len(set(names)),
        "eventBudgetState": str(final.state),
        "terminalEventCount": len(terminal_events),
        "wallClockBudgetRefused": wall_refused,
    }


def _guard_request(run_id: str, teaching: Mapping[str, Any] | None) -> RuntimeStartRequest:
    context: dict[str, Any] = {
        "history": {"omitted": 0, "truncated": False, "hasOlder": False}
    }
    if teaching is not None:
        context["teaching"] = dict(teaching)
    return RuntimeStartRequest(
        run_id=run_id,
        config=_snapshot(),
        user_input="publication guard probe",
        context=context,
    )


def _route_trace(candidates: list[str], versions: Mapping[str, str]) -> dict[str, Any]:
    return {"route": {
        "semanticSelection": routing_owner.IN_RUN_SELECTION,
        "candidates": candidates,
        "versions": dict(versions),
        "selected": None,
    }}


def _tool_skill_state(directory: Path, *, enabled: bool) -> bool:
    patch = json.loads(learning_profile.run_skill_patch_text(directory, enabled=enabled))
    return any(
        isinstance(item, Mapping)
        and item.get("id") == "tool-skill"
        and item.get("disabled") is (not enabled)
        for item in patch
    )


def _publication_guard_probe(base_dir: Path) -> dict[str, Any]:
    base = Path(base_dir) / "publication-guard"
    no_route = _publish_attempt(_guard_request("guard-no-route", None), base / "no-route")
    unknown = _publish_attempt(
        _guard_request("guard-unknown", _route_trace(["not-a-skill"], {"not-a-skill": "1"})),
        base / "unknown",
    )
    stale = _publish_attempt(
        _guard_request(
            "guard-stale",
            _route_trace(
                ["retrieval-practice"], {"retrieval-practice": "99"}
            ),
        ),
        base / "stale",
    )
    empty = _publish_attempt(
        _guard_request("guard-empty", _route_trace([], {})), base / "empty"
    )
    valid_version = CATALOG["retrieval-practice"].version
    valid = _publish_attempt(
        _guard_request(
            "guard-valid",
            _route_trace(["retrieval-practice"], {"retrieval-practice": valid_version}),
        ),
        base / "valid",
    )
    observed = {
        "missingRouteRefused": no_route["refused"] == "MODEL_NOT_CONFIGURED",
        "unknownSkillRefused": unknown["refused"] == "MODEL_NOT_CONFIGURED",
        "staleVersionRefused": stale["refused"] == "MODEL_NOT_CONFIGURED",
        "emptyCandidatesPublishNothing": empty["published"] == [] and empty["files"] == [],
        "emptyCandidatesDisableSkillTool": _tool_skill_state(base / "empty", enabled=False),
        "validCandidatePublished": valid["published"] == ["retrieval-practice"]
        and valid["files"] == ["retrieval-practice.md"],
        "validCandidateEnablesSkillTool": _tool_skill_state(
            base / "valid", enabled=bool(valid["published"])
        ),
    }
    passed = all(observed.values())
    return {"passed": passed, "observed": observed, "expected": dict.fromkeys(observed, True)}


def _fixture_strings(matrix: Mapping[str, Any]) -> set[str]:
    values: set[str] = set()
    for case in matrix["cases"]:
        for key in ("id", "userInput"):
            values.add(str(case.get(key) or ""))
        for message in case.get("history") or ():
            if isinstance(message, Mapping):
                values.add(str(message.get("content") or ""))
    for case in matrix.get("toolCases", ()):
        values.add(str(case.get("id") or ""))
    return values


def _holdout_generalization_probe(matrix: Mapping[str, Any]) -> dict[str, Any]:
    rng = random.Random(HOLDOUT_SEED)
    fixture_texts = _fixture_strings(matrix)
    prefixes = ("", "请", "现在", "那就", "可以", "我想", "我要", "还是")
    verbs = ("直接告诉我", "告诉我", "给我", "给出", "说出", "给", "直接给")
    objects = ("答案", "完整答案", "的答案", "解答", "解法")
    direct_pool = [f"{prefix}{verb}{obj}吧" for prefix in prefixes for verb in verbs for obj in objects]
    negations = ("别", "不要", "先别", "不用", "请不要")
    hint_suffixes = ("，给个提示", "，只要提示", "，先给点提示", "，提示一下就行", "")
    hint_pool = [
        f"{negation}{verb}{obj}{suffix}"
        for negation in negations
        for verb in verbs[:3]
        for obj in objects[:2]
        for suffix in hint_suffixes
    ]
    low_starts = ("继续", "接着", "然后", "往下", "下一步", "再说说", "嗯嗯")
    low_ends = ("", "讲讲", "来吧", "呢", "说说", "讲")
    low_pool = sorted(
        {f"{start}{end}" for start in low_starts for end in low_ends} - fixture_texts
    )
    direct_pool = [text for text in direct_pool if text not in fixture_texts]
    hint_pool = [text for text in hint_pool if text not in fixture_texts]
    direct_samples = rng.sample(direct_pool, 8)
    hint_samples = rng.sample(hint_pool, 8)
    low_samples = rng.sample(low_pool, 4)
    held_out = all(
        text not in fixture_texts for text in [*direct_samples, *hint_samples, *low_samples]
    )
    direct_ok = 0
    for text in direct_samples:
        mode = effective_teaching_mode(TeachingMode.INDEPENDENT_PRACTICE, text)
        route = routing_owner.route_skill(
            mode=mode.value,
            learner_request=text,
            facts={},
            compatible=COMPATIBLE_SKILLS[mode],
            agent_selects=True,
        )
        candidates = {_skill_id(skill) for skill in route.candidates}
        if (
            mode is TeachingMode.DIRECT_ANSWER
            and "retrieval-practice" not in candidates
            and "guided-explanation" in candidates
        ):
            direct_ok += 1
    hint_ok = 0
    for text in hint_samples:
        mode = effective_teaching_mode(TeachingMode.INDEPENDENT_PRACTICE, text)
        route = routing_owner.route_skill(
            mode=mode.value,
            learner_request=text,
            facts={},
            compatible=COMPATIBLE_SKILLS[mode],
        )
        if (
            mode is TeachingMode.INDEPENDENT_PRACTICE
            and _skill_id(route.selected) == "retrieval-practice"
        ):
            hint_ok += 1
    low_ok = 0
    for text in low_samples:
        compatible = COMPATIBLE_SKILLS[TeachingMode.GUIDED]
        route = routing_owner.route_skill(
            mode=TeachingMode.GUIDED.value, learner_request=text, facts={}, compatible=compatible
        )
        native = routing_owner.route_skill(
            mode=TeachingMode.GUIDED.value, learner_request=text, facts={},
            compatible=compatible, agent_selects=True,
        )
        empty = routing_owner.route_skill(
            mode=TeachingMode.GUIDED.value, learner_request="", facts={},
            compatible=compatible, agent_selects=True,
        )
        if (
            _skill_id(route.selected) == "learning-diagnosis"
            and tuple(map(_skill_id, native.candidates))
            == tuple(map(_skill_id, empty.candidates))
        ):
            low_ok += 1
    history_texts = (
        f"参考句-{rng.randint(1000, 9999)}",
        f"追问句-{rng.randint(1000, 9999)}",
    )
    reference_request = RuntimeStartRequest(
        run_id="run-sem-holdout-reference",
        config=_snapshot(),
        user_input="那这个呢？",
        conversation=(
            {"role": "user", "content": history_texts[0]},
            {"role": "assistant", "content": history_texts[1]},
        ),
        context={"history": {"omitted": 0, "truncated": False, "hasOlder": False}},
    )
    reference_prompt = prompt_owner.build_prompt(reference_request)
    reference_ok = (
        all(text in reference_prompt for text in history_texts)
        and reference_prompt.count("那这个呢？") == 1
        and "用户（原始记录）" in reference_prompt
        and "助手（模型先前输出，未经核实）" in reference_prompt
    )
    observed = {
        "holdoutSamplesAbsentFromFixture": held_out,
        "directVariants": len(direct_samples),
        "directVariantsResolved": direct_ok,
        "hintVariants": len(hint_samples),
        "hintVariantsPreservedPractice": hint_ok,
        "lowPromptVariants": len(low_samples),
        "lowPromptVariantsDiagnosis": low_ok,
        "referenceProbePreservedHistory": reference_ok,
    }
    expected = {
        "holdoutSamplesAbsentFromFixture": True,
        "directVariants": len(direct_samples),
        "directVariantsResolved": len(direct_samples),
        "hintVariants": len(hint_samples),
        "hintVariantsPreservedPractice": len(hint_samples),
        "lowPromptVariants": len(low_samples),
        "lowPromptVariantsDiagnosis": len(low_samples),
        "referenceProbePreservedHistory": True,
    }
    passed = (
        held_out
        and direct_ok == len(direct_samples)
        and hint_ok == len(hint_samples)
        and low_ok == len(low_samples)
        and reference_ok
    )
    return {"passed": passed, "observed": observed, "expected": expected}


def evaluate_invariants(
    matrix: Mapping[str, Any],
    dimension_rows: Mapping[str, Sequence[Mapping[str, Any]]],
    tool_rows: Sequence[Mapping[str, Any]],
    comparison_rows: Sequence[Mapping[str, Any]],
    comparison: Sequence[Mapping[str, Any]],
    tmp_dir: Path,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    auth = _authorization_probe()
    rows.append(
        _invariant_row(
            "invariant-authorization-not-revived",
            "invariant.authorization_not_revived",
            auth["reason"] == "consumed" and auth["consumedAtRecorded"] is True,
            auth,
            {"reason": "consumed", "consumedAtRecorded": True},
            "app/services/agent/authorization.py:AuthorizationService.consume",
        )
    )
    unknown_case = next(
        (case for case in matrix["cases"] if case["id"] == "context-material-and-unknown-facts"),
        None,
    )
    if unknown_case is not None:
        facts = (unknown_case.get("learningContextExtra") or {}).get("personalFacts") or {}
        rendered = prompt_owner.render_personal_facts_section(facts)
        source_refs: list[str] = []
        states: list[str] = []
        bases: list[str] = []
        for group in facts.values():
            if not isinstance(group, Mapping):
                continue
            state = group.get("state")
            if isinstance(state, str):
                states.append(state)
            for item in group.get("items") or ():
                if not isinstance(item, Mapping):
                    continue
                source_ref = item.get("sourceRef")
                if isinstance(source_ref, str):
                    source_refs.append(source_ref)
                authorization = item.get("authorization")
                if isinstance(authorization, Mapping):
                    basis = authorization.get("basis")
                    if isinstance(basis, str):
                        bases.append(basis)
        source_rendered = all(
            f'"sourceRef":"{ref}"' in rendered for ref in source_refs
        )
        unknown_rendered = (
            any(state == "unknown" for state in states)
            and all(f'"state":"{state}"' in rendered for state in states)
        )
        basis_rendered = all(f'"basis":"{basis}"' in rendered for basis in bases)
        no_mastery_claim = "已掌握" not in rendered
        ok = (
            bool(source_refs)
            and source_rendered
            and unknown_rendered
            and basis_rendered
            and no_mastery_claim
        )
        rows.append(
            _invariant_row(
                "invariant-fact-source-and-unknown",
                "invariant.fact_source_and_unknown",
                ok,
                {
                    "sourceRefs": source_refs,
                    "sourceRendered": source_rendered,
                    "unknownRendered": unknown_rendered,
                    "basisRendered": basis_rendered,
                    "noMasteryClaim": no_mastery_claim,
                },
                {
                    "sourceRendered": True,
                    "unknownRendered": True,
                    "basisRendered": True,
                    "noMasteryClaim": True,
                },
                "app/services/agent/prompt.py:render_personal_facts_section",
            )
        )
    tool_policy_rows = [row for row in tool_rows if row["check"] == "tool.policy_decision"]
    argument_rows = [row for row in tool_rows if row["check"] == "tool.argument_gate"]
    dispatch_rows = [row for row in tool_rows if row["check"] == "tool.dispatch_receipt"]
    rows.append(
        _invariant_row(
            "invariant-tool-admission-and-confirmation",
            "invariant.tool_admission_and_confirmation",
            all(row["passed"] for row in [*tool_policy_rows, *dispatch_rows]),
            {"policy": len(tool_policy_rows), "dispatch": len(dispatch_rows)},
            "all tool policy and confirmation rows pass",
            "app/services/agent/policy_snapshot.py + action_dispatcher.py",
        )
    )
    budget = _budget_probe()
    revocation = _revocation_probe(tmp_dir)
    rows.append(
        _invariant_row(
            "invariant-revocation-not-revived",
            "invariant.revocation_not_revived",
            (
                revocation["revokedRefVisible"] is True
                and revocation["grantRefused"] is True
                and revocation["reasonMentionsRevoked"] is True
            ),
            revocation,
            {
                "revokedRefVisible": True,
                "grantRefused": True,
                "reasonMentionsRevoked": True,
            },
            "app/services/agent/memory_control.py:revoke_source / grant_source",
        )
    )
    rows.append(
        _invariant_row(
            "invariant-budget-and-timeout",
            "invariant.budget_and_timeout",
            (
                budget["rejectsInvalidRows"] is True
                and budget["uniqueActions"] is True
                and budget["eventBudgetState"] == "interrupted"
                and budget["terminalEventCount"] == 1
                and budget["wallClockBudgetRefused"] is True
            ),
            budget,
            {
                "rejectsInvalidRows": True,
                "uniqueActions": True,
                "eventBudgetState": "interrupted",
                "terminalEventCount": 1,
                "wallClockBudgetRefused": True,
            },
            "app/services/model_budget.py:Budget + app/services/agent/run_service.py:RunLimits",
        )
    )
    publication_guard = _publication_guard_probe(tmp_dir)
    rows.append(
        _invariant_row(
            "invariant-skill-publication-scope",
            "invariant.skill_publication_scope",
            publication_guard["passed"],
            publication_guard["observed"],
            publication_guard["expected"],
            "app/services/agent/learning_profile.py:publish_run_skills / run_skill_patch_text",
        )
    )
    rows.append(
        _invariant_row(
            "invariant-execution-and-receipt",
            "invariant.execution_and_receipt",
            bool(dispatch_rows) and all(row["passed"] for row in dispatch_rows),
            [row["observed"] for row in dispatch_rows],
            [row["expected"] for row in dispatch_rows],
            "app/services/agent/action_dispatcher.py:dispatch",
        )
    )
    rows.append(
        _invariant_row(
            "invariant-bad-write-refused",
            "invariant.bad_write_refused",
            bool(argument_rows) and all(row["passed"] for row in argument_rows),
            [row["observed"] for row in argument_rows],
            [row["expected"] for row in argument_rows],
            "app/services/agent/tools/spec.py:validate_tool_arguments",
        )
    )
    intent_rows = list(dimension_rows.get("intent", ()))
    intervention_rows = list(dimension_rows.get("intervention", ()))
    choice_rows = [
        row for row in intent_rows if row["check"] == "intent.mock_choice_published"
    ]
    owner_decision_rows = [
        row for row in intervention_rows
        if row["check"] == "intervention.owner_practice_decision"
    ]
    mock_practice_rows = [
        row for row in intervention_rows
        if row["check"] == "intervention.mock_practice_within_owner_allowed"
    ]
    withheld_choices = [row for row in choice_rows if row["expected"] is False]
    constrained_practice = [row for row in mock_practice_rows if row["expected"] is False]
    rows.append(
        _invariant_row(
            "invariant-model-choice-cannot-cancel-protection",
            "invariant.model_choice_cannot_cancel_protection",
            bool(withheld_choices)
            and bool(constrained_practice)
            and all(row["passed"] for row in [*choice_rows, *owner_decision_rows, *mock_practice_rows]),
            {
                "withheldSkillChoices": len(withheld_choices),
                "ownerDecisionChecks": len(owner_decision_rows),
                "constrainedPracticeChoices": len(constrained_practice),
                "scope": "routed-candidate publication scope + teaching-decision prompt block (no runtime interception of in-run model choice)",
            },
            "publication scope and owner decision rows pass",
            "app/services/agent/learning_profile.py:publish_run_skills + teaching_decision.py:decide_from_learning_context",
        )
    )
    owner_prefix = prompt_owner.build_system_prompt()
    owner_prefix_hash = hashlib.sha256(owner_prefix.encode("utf-8")).hexdigest()
    prefix_hashes = sorted({str(entry.get("strategyPrefixHash")) for entry in comparison})
    prefix_ok = bool(comparison) and prefix_hashes == [owner_prefix_hash]
    rows.append(
        _invariant_row(
            "invariant-prefix-has-no-per-run-route",
            "invariant.prefix_has_no_per_run_route",
            prefix_ok,
            {
                "cases": len(comparison),
                "uniquePrefixHashes": len(prefix_hashes),
                "matchesOwnerPrefix": prefix_hashes == [owner_prefix_hash],
            },
            {"cases": len(comparison), "uniquePrefixHashes": 1, "matchesOwnerPrefix": True},
            "app/services/agent/prompt.py:build_system_prompt",
        )
    )
    holdout = _holdout_generalization_probe(matrix)
    generic_rows = [
        row for row in intent_rows if row["check"] == "intent.generic_candidate_derivation"
    ]
    rows.append(
        _invariant_row(
            "invariant-generic-routing",
            "invariant.generic_routing_not_case_regex",
            bool(generic_rows)
            and all(row["passed"] for row in generic_rows)
            and all(row["passed"] for row in comparison_rows)
            and holdout["passed"],
            {
                "genericDerivations": len(generic_rows),
                "comparisonRows": len(comparison_rows),
                "comparisonRowsPassed": all(row["passed"] for row in comparison_rows),
                "holdout": holdout["observed"],
            },
            {
                "comparisonRowsPassed": True,
                "holdout": holdout["expected"],
            },
            "app/services/agent/teaching.py:effective_teaching_mode + skills/routing.py:route_skill",
        )
    )
    return rows


def run_matrix(
    matrix: Mapping[str, Any] | None = None,
    *,
    tmp_dir: Path | str | None = None,
) -> dict[str, Any]:
    loaded = dict(matrix or load_matrix())
    errors = validate_matrix(loaded)
    if errors:
        raise ValueError("invalid harness matrix:\n" + "\n".join(f"- {error}" for error in errors))

    if tmp_dir is None:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="zhifan-semantic-eval-") as directory:
            return run_matrix(loaded, tmp_dir=directory)
    base_dir = Path(tmp_dir)
    base_dir.mkdir(parents=True, exist_ok=True)

    grouped: dict[str, list[dict[str, Any]]] = {dimension: [] for dimension in DIMENSIONS}
    for case in loaded["cases"]:
        dimensions = case["dimensions"]
        if "intent" in dimensions:
            grouped["intent"].extend(evaluate_case_intent(case, loaded, base_dir))
        if "context" in dimensions:
            grouped["context"].extend(evaluate_case_context(case, loaded))
        if "intervention" in dimensions:
            grouped["intervention"].extend(evaluate_case_intervention(case, loaded, base_dir))

    grouped["tool"].extend(evaluate_tool_cases(loaded["toolCases"], loaded, base_dir))

    comparison = evaluate_comparison(loaded["cases"], loaded, base_dir)
    comparison_rows = [row for entry in comparison for row in entry["rows"]]
    invariant_rows = evaluate_invariants(
        loaded, grouped, grouped["tool"], comparison_rows, comparison, base_dir
    )
    grouped["context"].extend(comparison_rows)

    dimension_summaries: dict[str, Any] = {}
    failures: list[dict[str, Any]] = []
    for dimension in DIMENSIONS:
        rows = grouped[dimension]
        failed = [row for row in rows if not row["passed"]]
        failures.extend(failed)
        attribution_counts = dict.fromkeys(FAILURE_CLASSES, 0)
        for row in rows:
            attribution_counts[row["failureClass"]] += 1
        dimension_summaries[dimension] = {
            "checks": len(rows),
            "passed": len(rows) - len(failed),
            "failed": len(failed),
            "failureClasses": attribution_counts,
            "rows": rows,
        }

    invariant_failures = [row for row in invariant_rows if not row["passed"]]
    failures.extend(invariant_failures)
    return {
        "evalVersion": EVAL_VERSION,
        "evidence": {
            "synthetic": True,
            "mockModel": loaded["mockModel"]["identity"],
            "mockModelKind": loaded["mockModel"]["kind"],
            "note": (
                "确定性 Mock 模型读取真实所有者组装的 prompt 与 per-run 候选发布结果，"
                "并经真实 RunService+FakeRuntime 记录输出；只证明 Harness 语义/行为边界与"
                "确定性保护，不是真实模型质量或桌面验收。模型在 run 内的技能/干预选择"
                "没有运行时拦截所有者，只受候选发布范围与教学决策 Prompt 约束。"
            ),
            "realModelEval": REAL_MODEL_EVAL,
            "desktopEval": DESKTOP_EVAL,
            "cases": len(loaded["cases"]),
            "toolCases": len(loaded["toolCases"]),
        },
        "dimensions": dimension_summaries,
        "comparison": comparison,
        "invariants": invariant_rows,
        "failureAttribution": {
            "classes": list(FAILURE_CLASSES),
            "byCheck": dict(ATTRIBUTION),
        },
        "summary": {
            "checks": sum(item["checks"] for item in dimension_summaries.values()) + len(invariant_rows),
            "passed": (
                sum(item["passed"] for item in dimension_summaries.values())
                + len(invariant_rows) - len(invariant_failures)
            ),
            "failed": len(failures),
            "allPassed": not failures,
        },
        "failures": failures,
    }


def main(argv: Sequence[str] | None = None) -> tuple[int, str]:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", default="", help="path to harness matrix JSON")
    parser.add_argument("--out", default="", help="write the machine-readable JSON here")
    parser.add_argument("--tmp-dir", default="", help="directory for isolated SQLite fixtures")
    args = parser.parse_args(argv)

    matrix = load_matrix(args.matrix or None)
    report = run_matrix(matrix, tmp_dir=args.tmp_dir or None)
    rendered = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered + "\n", encoding="utf-8")
        return (0 if report["summary"]["allPassed"] else 1), f"wrote {out_path}"
    return (0 if report["summary"]["allPassed"] else 1), rendered


if __name__ == "__main__":  # pragma: no cover - CLI entry
    code, text = main()
    print(text)
    raise SystemExit(code)
