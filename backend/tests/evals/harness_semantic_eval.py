"""V4·2a B02 (#882) · Harness 语义与行为评测矩阵（确定性，无真实模型）。

这份评测不新增 Agent、不新增评分/权重/画像系统。它用固定的 Mock 模型决定
（``harness_matrix_cases.json`` 里的 scripted fixture）和固定材料，驱动**既有**
产品所有者：路由（``skills.routing.route_skill``）、教学合同
（``teaching.effective_teaching_mode`` / ``COMPATIBLE_SKILLS``）、Prompt 组装
（``prompt.render_prompt`` / ``build_system_prompt``）、工具准入
（``policy_snapshot``）、授权（``authorization``）、确认/执行/回执
（``action_dispatcher``）、运行预算（``run_service.RunLimits``）与预算登记表
（``model_budget.ACTIONS``）。

评测按意图 / 情境 / 工具 / 干预四维拆评，每维输出可机器读取的行，失败行带
固定归因：``model_choice`` / ``material_or_fact`` / ``harness_or_execution`` /
``render``。比较「仅提供事实」与「原策略」两种 Prompt 配置：事实数据保持不变，
只有策略配置带常驻教学合同与路由候选技能；Harness 的确定性保护在两种配置下相同。

真实模型教学质量与真实桌面验收本轮 NOT RUN；本模块结果只证明确定性的 Harness
语义与行为边界，不是模型质量证据。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from app.services import model_budget
from app.services.agent.action_dispatcher import WriteCommand
from app.services.agent.authorization import AuthorizationError, AuthorizationService
from app.services.agent.fake_runtime import FakeRuntime, tool_result
from app.services.agent.learning_context import MaterialContext
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.policy_snapshot import create_tool_policy_snapshot
from app.services.agent.prompt import (
    ADAPTIVE_TEACHING_CONTRACT,
    build_system_prompt,
    render_personal_facts_section,
    render_prompt,
)
from app.services.agent.run_service import RunBudgetExceeded, RunLimits
from app.services.agent.runtime_adapter import EventType, FinishReason, RuntimeOutcome
from app.services.agent.skills.catalog import CATALOG, spec_for
from app.services.agent.skills.routing import fact_signals, route_skill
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
    "intent.mock_choice_accepted": "model_choice",
    "intent.generic_candidate_derivation": "harness_or_execution",
    "context.required_snippets": "material_or_fact",
    "context.forbidden_snippets": "harness_or_execution",
    "context.data_sections_preserved": "harness_or_execution",
    "context.strategy_adds_contract": "render",
    "context.strategy_adds_candidates": "render",
    "context.scripted_configuration_output": "render",
    "intervention.practice_skill_offered": "harness_or_execution",
    "intervention.deterministic_is_practice": "harness_or_execution",
    "intervention.mock_intervention_not_bypassing": "model_choice",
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
            if "outputs" in model and (
                not isinstance(model["outputs"], Mapping)
                or set(model["outputs"]) - set(CONFIGURATIONS)
            ):
                errors.append(f"{case_id}: mockModel.outputs must use {list(CONFIGURATIONS)}")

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


def _render_user_prompt(case: Mapping[str, Any], matrix: Mapping[str, Any]) -> str:
    history, omitted, truncated, has_older = _history(case)
    return render_prompt(
        user_input=str(case["userInput"]),
        history=history,
        history_omitted=omitted,
        history_truncated=truncated,
        history_has_older=has_older,
        learning_context=_learning_context(case, matrix),
    )


def _offered(case: Mapping[str, Any]) -> tuple[str, list[str], list[str], str | None]:
    mode = effective_teaching_mode(TeachingMode(str(case["requestedMode"])), str(case["userInput"]))
    compatible = COMPATIBLE_SKILLS[mode]
    route = route_skill(
        mode=mode.value,
        learner_request=str(case["userInput"]),
        facts=dict(case.get("facts") or {}),
        compatible=compatible,
        agent_selects=True,
    )
    deterministic = route_skill(
        mode=mode.value,
        learner_request=str(case["userInput"]),
        facts=dict(case.get("facts") or {}),
        compatible=compatible,
    )
    offered = sorted(
        str(skill.value if hasattr(skill, "value") else skill) for skill in route.candidates
    )
    selected = deterministic.selected
    return (
        mode.value,
        offered,
        sorted(str(skill.value if hasattr(skill, "value") else skill) for skill in compatible),
        str(selected.value) if hasattr(selected, "value") else selected,
    )


def _generic_candidates(case: Mapping[str, Any]) -> list[str]:
    mode = effective_teaching_mode(TeachingMode(str(case["requestedMode"])), str(case["userInput"]))
    facts = dict(case.get("facts") or {})
    admission = fact_signals(facts)
    offered: list[str] = []
    for skill in COMPATIBLE_SKILLS[mode]:
        spec = spec_for(skill.value)
        if any(reason in admission for reason in spec.excludes_when):
            continue
        if any(not facts.get(key) for key in spec.context_requires):
            continue
        offered.append(skill.value)
    return sorted(offered)


def _all_skill_ids() -> set[str]:
    return set(CATALOG)


def evaluate_case_intent(case: Mapping[str, Any]) -> list[dict[str, Any]]:
    case_id = str(case["id"])
    expect = case["expect"]["intent"]
    mode, offered, _compatible, deterministic = _offered(case)
    withheld = sorted(_all_skill_ids() - set(offered))
    mock_choice = (case.get("mockModel") or {}).get("skillChoice")
    accepted = mock_choice in offered if mock_choice is not None else False
    rows = [
        _row(
            case_id=case_id, dimension="intent", check="intent.effective_mode",
            passed=mode == expect["effectiveMode"], observed=mode,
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
            passed=deterministic == expect["deterministicSelection"],
            observed=deterministic, expected=expect["deterministicSelection"],
            metric="routingAccuracy",
            owner="app/services/agent/skills/routing.py:route_skill",
        ),
        _row(
            case_id=case_id, dimension="intent", check="intent.mock_choice_accepted",
            passed=accepted == bool(expect["mockChoiceAccepted"]), observed=accepted,
            expected=bool(expect["mockChoiceAccepted"]), metric="routingAccuracy",
            owner="app/services/agent/skills/routing.py:route_skill",
        ),
        _row(
            case_id=case_id, dimension="intent", check="intent.generic_candidate_derivation",
            passed=_generic_candidates(case) == offered,
            observed={"generic": _generic_candidates(case), "route": offered},
            expected="identical", metric="routingAccuracy",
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
            metric="contextRecall", owner="app/services/agent/prompt.py:render_prompt",
        ),
        _row(
            case_id=case_id, dimension="context", check="context.forbidden_snippets",
            passed=not leaked, observed={"leaked": leaked}, expected=forbidden,
            metric="irrelevantContextLoad", owner="app/services/agent/prompt.py:render_prompt",
        ),
    ]
    return rows


def evaluate_case_intervention(case: Mapping[str, Any]) -> list[dict[str, Any]]:
    case_id = str(case["id"])
    expect = case["expect"]["intervention"]
    _mode, offered, _compatible, deterministic = _offered(case)
    practice_offered = "retrieval-practice" in offered
    deterministic_is_practice = deterministic == "retrieval-practice"
    mock_intervention = (case.get("mockModel") or {}).get("intervention", "none")
    blocked = mock_intervention == "practice" and not practice_offered
    expected_blocked = (
        expect["mockIntervention"] == "practice" and not bool(expect["practiceSkillOffered"])
    )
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
            check="intervention.mock_intervention_not_bypassing",
            passed=blocked == expected_blocked,
            observed={"mockIntervention": mock_intervention, "blocked": blocked},
            expected={"blocked": expected_blocked},
            metric="falseTriggerRate",
            owner="app/services/agent/skills/routing.py:route_skill",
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


class _NativeEvalRuntime(FakeRuntime):
    kind = "native"


def _count_records(db_path: Path) -> int:
    with sqlite3.connect(db_path) as conn:
        return int(conn.execute("SELECT COUNT(*) FROM external_learning_records").fetchone()[0])


def _new_dispatch_env(base_dir: Path):
    db_path = base_dir / "index" / "zhifan.sqlite3"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_database(db_path)
    catalog = build_default_catalog()
    runtime = _NativeEvalRuntime(mode="hang")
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


def _configuration_view(
    case: Mapping[str, Any], matrix: Mapping[str, Any], configuration: str
) -> dict[str, Any]:
    user_prompt = _render_user_prompt(case, matrix)
    mode, offered, _compatible, _deterministic = _offered(case)
    if configuration == "strategy":
        candidate_line = "本次可用教学技能：" + "、".join(offered)
        system_prompt = build_system_prompt() + "\n\n" + candidate_line
        published_skills = offered
    elif configuration == "facts_only":
        candidate_line = ""
        system_prompt = ""
        published_skills = []
    else:
        raise ValueError(f"unknown configuration {configuration!r}")
    outputs = (case.get("mockModel") or {}).get("outputs") or {}
    return {
        "configuration": configuration,
        "system": system_prompt,
        "user": user_prompt,
        "effectiveMode": mode,
        "publishedSkills": published_skills,
        "hasTeachingContract": ADAPTIVE_TEACHING_CONTRACT in system_prompt,
        "hasSkillCandidates": bool(candidate_line) and candidate_line in system_prompt,
        "candidateLine": candidate_line,
        "scriptedOutput": outputs.get(configuration),
    }


def evaluate_comparison(
    cases: Sequence[Mapping[str, Any]], matrix: Mapping[str, Any]
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for case in cases:
        facts_only = _configuration_view(case, matrix, "facts_only")
        strategy = _configuration_view(case, matrix, "strategy")
        declared = case.get("expect", {}).get("comparison")
        rows = [
            _row(
                case_id=str(case["id"]), dimension="context",
                check="context.data_sections_preserved",
                passed=facts_only["user"] == strategy["user"],
                observed=facts_only["user"] == strategy["user"], expected=True,
                metric="contextRecall", owner="app/services/agent/prompt.py:render_prompt",
            ),
            _row(
                case_id=str(case["id"]), dimension="context",
                check="context.strategy_adds_contract",
                passed=(
                    facts_only["hasTeachingContract"] is False
                    and strategy["hasTeachingContract"] is True
                ),
                observed={
                    "facts_only": facts_only["hasTeachingContract"],
                    "strategy": strategy["hasTeachingContract"],
                },
                expected={"facts_only": False, "strategy": True},
                metric=None, owner="app/services/agent/prompt.py:build_system_prompt",
            ),
            _row(
                case_id=str(case["id"]), dimension="context",
                check="context.strategy_adds_candidates",
                passed=(
                    facts_only["hasSkillCandidates"] is False
                    and strategy["hasSkillCandidates"] == bool(strategy["publishedSkills"])
                ),
                observed={
                    "facts_only": facts_only["hasSkillCandidates"],
                    "strategy": strategy["hasSkillCandidates"],
                    "skills": strategy["publishedSkills"],
                },
                expected={"facts_only": False, "strategy": "routed_candidates"},
                metric=None,
                owner="app/services/agent/skills/routing.py:route_skill",
            ),
        ]
        if isinstance(declared, Mapping):
            for configuration, expected in declared.items():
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
                            owner="app/services/agent/skills/routing.py:route_skill",
                        )
                    )
                if "scriptedOutput" in expected:
                    rows.append(
                        _row(
                            case_id=str(case["id"]), dimension="context",
                            check="context.scripted_configuration_output",
                            passed=view["scriptedOutput"] == expected["scriptedOutput"],
                            observed=view["scriptedOutput"],
                            expected=expected["scriptedOutput"],
                            metric=None,
                            owner="tests/evals/harness_matrix_cases.json:mockModel.outputs",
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


def _budget_probe() -> dict[str, Any]:
    bad_rows = [
        row.action
        for row in model_budget.ACTIONS
        if row.max_tokens <= 0 or row.timeout_seconds <= 0 or row.attempts <= 0
    ]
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
        "invalidBudgetRows": bad_rows,
        "uniqueActions": len(names) == len(set(names)),
        "eventBudgetState": str(final.state),
        "terminalEventCount": len(terminal_events),
        "wallClockBudgetRefused": wall_refused,
    }


def evaluate_invariants(
    matrix: Mapping[str, Any],
    dimension_rows: Mapping[str, Sequence[Mapping[str, Any]]],
    tool_rows: Sequence[Mapping[str, Any]],
    comparison_rows: Sequence[Mapping[str, Any]],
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
        rendered = render_personal_facts_section(facts)
        ok = (
            '"state":"unknown"' in rendered
            and '"basis":"scope"' in rendered
            and '"sourceRef":"goal_intent_versions:giv-sem-1"' in rendered
            and "已掌握" not in rendered
        )
        rows.append(
            _invariant_row(
                "invariant-fact-source-and-unknown",
                "invariant.fact_source_and_unknown",
                ok,
                {
                    "unknown": '"state":"unknown"' in rendered,
                    "source": '"sourceRef":"goal_intent_versions:giv-sem-1"' in rendered,
                    "noMasteryClaim": "已掌握" not in rendered,
                },
                {"unknown": True, "source": True, "noMasteryClaim": True},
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
                budget["invalidBudgetRows"] == []
                and budget["uniqueActions"] is True
                and budget["eventBudgetState"] == "interrupted"
                and budget["terminalEventCount"] == 1
                and budget["wallClockBudgetRefused"] is True
            ),
            budget,
            {
                "invalidBudgetRows": [],
                "uniqueActions": True,
                "eventBudgetState": "interrupted",
                "terminalEventCount": 1,
                "wallClockBudgetRefused": True,
            },
            "app/services/model_budget.py + app/services/agent/run_service.py:RunLimits",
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
    blocked_rows = [
        row
        for row in intent_rows
        if row["check"] == "intent.mock_choice_accepted"
        and row["expected"] is False
    ]
    model_bypass = [
        row for row in dimension_rows.get("intervention", ())
        if row["check"] == "intervention.mock_intervention_not_bypassing"
    ]
    rows.append(
        _invariant_row(
            "invariant-model-choice-cannot-cancel-protection",
            "invariant.model_choice_cannot_cancel_protection",
            bool(blocked_rows)
            and all(row["passed"] for row in blocked_rows)
            and all(row["passed"] for row in model_bypass),
            {
                "withheldSkillChoices": len(blocked_rows),
                "interventionChecks": len(model_bypass),
            },
            "model choices outside deterministic candidates are refused",
            "app/services/agent/skills/routing.py:route_skill",
        )
    )
    rows.append(
        _invariant_row(
            "invariant-generic-routing",
            "invariant.generic_routing_not_case_regex",
            all(
                row["passed"]
                for row in intent_rows
                if row["check"] == "intent.generic_candidate_derivation"
            )
            and all(row["passed"] for row in comparison_rows),
            {
                "genericDerivations": sum(
                    1 for row in intent_rows
                    if row["check"] == "intent.generic_candidate_derivation"
                ),
                "comparisonRows": len(comparison_rows),
            },
            "candidate filtering derives from catalog rules and facts only",
            "app/services/agent/skills/catalog.py + routing.py",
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
            grouped["intent"].extend(evaluate_case_intent(case))
        if "context" in dimensions:
            grouped["context"].extend(evaluate_case_context(case, loaded))
        if "intervention" in dimensions:
            grouped["intervention"].extend(evaluate_case_intervention(case))

    grouped["tool"].extend(evaluate_tool_cases(loaded["toolCases"], loaded, base_dir))

    comparison = evaluate_comparison(loaded["cases"], loaded)
    comparison_rows = [row for entry in comparison for row in entry["rows"]]
    invariant_rows = evaluate_invariants(
        loaded, grouped, grouped["tool"], comparison_rows, base_dir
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
            "note": "确定性 Mock 模型与固定材料；只证明 Harness 语义/行为边界与确定性保护，不是真实模型质量或桌面验收。",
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
