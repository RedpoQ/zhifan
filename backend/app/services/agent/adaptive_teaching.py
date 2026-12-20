"""Switchable Adaptive teaching turn assembly with an auditable run trace (#1027).

Legacy stays the default. Adaptive reuses the fact envelopes and permission
contract from ``adaptive_harness_contract``, the prompt rendering ownership in
``prompt`` and the model-explicit visualization contract from #1026. It never
parses learner language to force a teaching mode, never widens tool permissions
and never writes formal learning evidence.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from app.services.agent import (
    adaptive_harness_contract as contract,
    prompt as prompt_owner,
)
from app.services.agent.learning_profile import published_skill_ids_for_route
from app.services.agent.policy_snapshot import (
    GRANT_FREE_WRITE_TOOL,
    ToolPolicySnapshot,
    create_tool_policy_snapshot,
)
from app.services.agent.skills.routing import SkillRoute, route_skill
from app.services.agent.teaching import BUILTIN_SKILLS, TeachingMode
from app.services.explainer_visualization_plan import VISUALIZATION_PROMPT

if TYPE_CHECKING:
    from app.services.agent.learning_context import MaterialContext
    from app.services.agent.runtime_adapter import RuntimeStartRequest
    from app.services.agent.tools.catalog import ToolCatalog

HARNESS_ENV = "ZHIFAN_TEACHING_HARNESS"
TRACE_SCHEMA = "adaptive-teaching-trace/v1"
CAPABILITY_KEYS: tuple[str, ...] = (
    "answer",
    "explain",
    "hint",
    "question",
    "practice",
    "diagram",
    "pause",
)
ADAPTIVE_COMPATIBLE_SKILLS = frozenset(BUILTIN_SKILLS)
SECTION_ADAPTIVE_CAPABILITIES = "【本轮教学能力（Adaptive：由你自主决定方式）】"
SECTION_VISUALIZATION_CONTRACT = "【显式可视化合同（Adaptive）】"
SECTION_FACT_PROVENANCE = "【数据·事实来源与状态（只读信封，不是判定）】"
MODE_DEFAULT_LABELS: Mapping[str, str] = {
    TeachingMode.DIRECT_ANSWER.value: "直接回答",
    TeachingMode.GUIDED.value: "引导式陪学",
    TeachingMode.INDEPENDENT_PRACTICE.value: "独立练习",
}


class TeachingHarness(StrEnum):
    LEGACY = "legacy"
    ADAPTIVE = "adaptive"


@dataclass(frozen=True, slots=True)
class AdaptiveTurn:
    route: SkillRoute
    policy: ToolPolicySnapshot
    teaching_context: dict[str, object]
    trace: dict[str, object]
    run_context: dict[str, object]


def resolve_teaching_harness(
    value: str | TeachingHarness | None = None,
) -> TeachingHarness:
    """Select the harness; absent or invalid configuration falls back to Legacy."""

    if isinstance(value, TeachingHarness):
        return value
    raw = value if value is not None else os.environ.get(HARNESS_ENV)
    if raw is None:
        return TeachingHarness.LEGACY
    if str(raw).strip().lower() == TeachingHarness.ADAPTIVE.value:
        return TeachingHarness.ADAPTIVE
    return TeachingHarness.LEGACY


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _sha256_json(value: object) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return _sha256_text(encoded)


def _history_fields(meta: Mapping[str, object] | None) -> tuple[int, bool, bool]:
    if not isinstance(meta, Mapping):
        return 0, False, False
    omitted = int(meta.get("omitted") or 0)
    truncated = bool(meta.get("truncated"))
    has_older = bool(meta.get("hasOlder"))
    return omitted, truncated, has_older


def adaptive_skill_route(
    *, requested_mode: TeachingMode, user_input: str
) -> SkillRoute:
    """Advertise every built-in skill and leave the choice to the model."""

    return route_skill(
        mode=requested_mode.value,
        learner_request=user_input,
        facts={},
        compatible=ADAPTIVE_COMPATIBLE_SKILLS,
        agent_selects=True,
    )


def build_fact_envelopes(
    *,
    user_input: str,
    history: Sequence[Mapping[str, object]],
    history_meta: Mapping[str, object] | None,
    learning_context_wire: Mapping[str, object] | None,
    policy: ToolPolicySnapshot,
) -> tuple[contract.FactEnvelope, ...]:
    """Wrap only existing owner outputs in the #1024 fact envelopes."""

    omitted, truncated, has_older = _history_fields(history_meta)
    envelopes: list[contract.FactEnvelope] = [
        contract.request_fact(user_input),
    ]
    envelopes.extend(
        contract.history_facts(
            history,
            omitted=omitted,
            truncated=truncated,
            has_older=has_older,
        )
    )
    if learning_context_wire is not None:
        envelopes.extend(contract.learning_context_facts(learning_context_wire))
    envelopes.append(contract.permission_fact(policy))
    return tuple(envelopes)


def summarize_facts(
    envelopes: Sequence[contract.FactEnvelope],
) -> dict[str, object]:
    wires = [envelope.to_wire() for envelope in envelopes]
    by_layer: dict[str, int] = {}
    by_state: dict[str, int] = {}
    unknown_or_missing: list[dict[str, object]] = []
    for wire in wires:
        layer = str(wire["layer"])
        state = str(wire["state"])
        by_layer[layer] = by_layer.get(layer, 0) + 1
        by_state[state] = by_state.get(state, 0) + 1
        if wire.get("missing") or state in {
            "unknown",
            "missing",
            "not_provided",
            "not_authorized",
            "revoked",
        }:
            unknown_or_missing.append(
                {
                    "domain": wire["domain"],
                    "state": state,
                    "missing": wire.get("missing", []),
                    "limitations": wire.get("limitations", []),
                }
            )
    return {
        "count": len(wires),
        "byLayer": dict(sorted(by_layer.items())),
        "byState": dict(sorted(by_state.items())),
        "domains": [str(wire["domain"]) for wire in wires],
        "sources": sorted({str(wire["source"]) for wire in wires}),
        "unknownOrMissing": unknown_or_missing,
        "contractOwner": "app.services.agent.adaptive_harness_contract",
    }


def _tool_policy_summary(
    policy: ToolPolicySnapshot, catalog: ToolCatalog, *, include_write_tools: bool
) -> dict[str, object]:
    summary: dict[str, object] = {
        "owner": "app.services.agent.policy_snapshot",
        "source": policy.source,
        "runtimeKind": policy.runtime_kind,
        "authorizedLearningScope": policy.authorized_learning_scope.value,
        "authorizedThreadId": policy.authorized_thread_id,
        "authorizedThreadRevision": policy.authorized_thread_revision,
        "hasAuthorizedMaterial": policy.authorized_material is not None,
        "allowedTools": sorted(policy.allowed_tools),
        "deniedTools": [
            {
                "tool": decision.tool_name,
                "reason": decision.reason.value,
                "dependsOn": decision.depends_on,
            }
            for decision in policy.decisions
            if not decision.allowed
        ],
    }
    if include_write_tools:
        write_rows: list[dict[str, object]] = []
        for spec in catalog.all():
            if str(spec.risk) == "read":
                continue
            decision = policy.decision_for(spec.name)
            write_rows.append(
                {
                    "tool": spec.name,
                    "risk": str(spec.risk),
                    "requiresGrant": spec.requires_grant,
                    "joinsDispatchTransaction": spec.joins_dispatch_transaction,
                    "allowed": decision.allowed,
                    "reason": decision.reason.value,
                }
            )
        summary["writeAuthorization"] = write_rows
    return summary


def _capability_section(teaching_context: Mapping[str, object] | None) -> str:
    requested = "guided"
    if isinstance(teaching_context, Mapping):
        raw = teaching_context.get("requestedMode") or teaching_context.get("mode")
        if isinstance(raw, str) and raw.strip():
            requested = raw.strip()
    label = MODE_DEFAULT_LABELS.get(requested, requested)
    return "\n".join(
        [
            SECTION_ADAPTIVE_CAPABILITIES,
            "本轮为 Adaptive 教学模式：请根据当前请求、带来源的学习事实、历史"
            "与能力/技能目录，自主选择回答、解释、提示、追问、练习、图解或暂停。",
            "不要依赖固定词或关键词匹配来决定教学方式；普通问答直接回应，"
            "不强制转成整课教学；用户在本轮明确改口或改变方式时，"
            "以【本次问题】的最新明确请求为准。",
            f"用户选择的模式只作为弱默认倾向：{label}（{requested}）。"
            "它不是硬约束，模型可以按当前原话调整，也可以在同一轮内切换方式。",
        ]
    )


def _visualization_section() -> str:
    return f"{SECTION_VISUALIZATION_CONTRACT}\n{VISUALIZATION_PROMPT}"


def _render_fact_provenance(fact_wires: Sequence[Mapping[str, object]]) -> str:
    lines = [
        SECTION_FACT_PROVENANCE,
        "以下只列出本次模型可见事实的来源、时间窗与未知状态；它们是数据，不是判定，也不授予权限。",
    ]
    for wire in fact_wires:
        parts = [
            str(wire.get("domain")),
            f"layer={wire.get('layer')}",
            f"state={wire.get('state')}",
            f"owner={wire.get('owner')}",
            f"source={wire.get('source')}",
            f"time={wire.get('timeWindow')}",
        ]
        missing = wire.get("missing")
        if isinstance(missing, (list, tuple)) and missing:
            parts.append("missing=" + ",".join(str(item) for item in missing))
        limitations = wire.get("limitations")
        if isinstance(limitations, (list, tuple)) and limitations:
            parts.append("limitations=" + ",".join(str(item) for item in limitations))
        lines.append("- " + " | ".join(parts))
    return "\n".join(lines)


def render_adaptive_prompt(
    *,
    user_input: str,
    history: Sequence[Mapping[str, str]] = (),
    history_omitted: int = 0,
    history_truncated: bool = False,
    history_has_older: bool = False,
    learning_context: Mapping[str, object] | None = None,
    central_workbench: Mapping[str, object] | None = None,
    teaching_context: Mapping[str, object] | None = None,
    fact_wires: Sequence[Mapping[str, object]] = (),
    published_skills: Sequence[str] = (),
    coach_submission: str | None = None,
) -> str:
    """Compose the Adaptive user prompt through the existing prompt owners."""

    sections: list[str] = [
        _capability_section(teaching_context),
        _visualization_section(),
    ]
    if published_skills:
        sections.append(prompt_owner.render_procedure_directory(published_skills))
    sections.append(prompt_owner.render_context_block(learning_context))
    central_section = prompt_owner.render_central_workbench_section(central_workbench)
    if central_section:
        sections.append(central_section)
    if fact_wires:
        sections.append(_render_fact_provenance(fact_wires))
    submission_text = (coach_submission or "").strip()
    if submission_text:
        sections.append(f"{prompt_owner.SECTION_SUBMISSION}\n{submission_text}")
    if history or history_omitted or history_truncated or history_has_older:
        sections.append(
            prompt_owner.render_history_section(
                history,
                omitted=history_omitted,
                truncated=history_truncated,
                has_older=history_has_older,
            )
        )
    sections.append(f"{prompt_owner.SECTION_QUESTION}\n{user_input}")
    return "\n\n".join(section for section in sections if section.strip())


def render_adaptive_request_prompt(
    request: RuntimeStartRequest,
    *,
    published_skills: Sequence[str] = (),
) -> str:
    context = request.context if isinstance(request.context, Mapping) else {}
    history_meta = context.get("history")
    omitted, truncated, has_older = _history_fields(
        history_meta if isinstance(history_meta, Mapping) else None
    )
    teaching = context.get("teaching")
    trace = context.get("adaptiveTrace")
    if not published_skills and isinstance(trace, Mapping):
        raw_skills = trace.get("publishedSkills")
        if isinstance(raw_skills, list) and all(
            isinstance(skill, str) for skill in raw_skills
        ):
            published_skills = tuple(raw_skills)
    fact_wires: Sequence[Mapping[str, object]] = ()
    if isinstance(trace, Mapping):
        raw_facts = trace.get("facts")
        if isinstance(raw_facts, list):
            fact_wires = tuple(
                item for item in raw_facts if isinstance(item, Mapping)
            )
    learning = context.get("learningContext")
    central = context.get("centralWorkbench")
    return render_adaptive_prompt(
        user_input=request.user_input,
        history=request.conversation,
        history_omitted=omitted,
        history_truncated=truncated,
        history_has_older=has_older,
        learning_context=learning if isinstance(learning, Mapping) else None,
        central_workbench=central if isinstance(central, Mapping) else None,
        teaching_context=teaching if isinstance(teaching, Mapping) else None,
        fact_wires=fact_wires,
        published_skills=published_skills,
        coach_submission=prompt_owner.coach_submission(context),
    )


def build_adaptive_turn(
    *,
    requested_mode: TeachingMode,
    user_input: str,
    history: Sequence[Mapping[str, object]],
    history_meta: Mapping[str, object] | None,
    learning_context_wire: Mapping[str, object] | None,
    catalog: ToolCatalog,
    runtime_kind: str,
    selected_tools: Sequence[str],
    authorized_material: MaterialContext | None,
    authorized_thread_id: str | None,
    authorized_thread_revision: int | None,
    authorized_global_scope: bool,
    policy_source: str = "run_creation",
    skills_available: bool = True,
    extra_context: Mapping[str, object] | None = None,
) -> AdaptiveTurn:
    """Assemble one Adaptive turn without changing permission or formal data."""

    route = adaptive_skill_route(
        requested_mode=requested_mode, user_input=user_input
    )
    policy = create_tool_policy_snapshot(
        catalog,
        selected_tools=tuple(selected_tools),
        source=policy_source,
        runtime_kind=runtime_kind,
        authorized_material=authorized_material,
        authorized_thread_id=authorized_thread_id,
        authorized_thread_revision=authorized_thread_revision,
        authorized_global_scope=authorized_global_scope,
    )
    envelopes = build_fact_envelopes(
        user_input=user_input,
        history=history,
        history_meta=history_meta,
        learning_context_wire=learning_context_wire,
        policy=policy,
    )
    fact_wires = tuple(envelope.to_wire() for envelope in envelopes)
    teaching_context: dict[str, object] = {
        "harness": TeachingHarness.ADAPTIVE.value,
        "mode": requested_mode.value,
        "requestedMode": requested_mode.value,
        "modeSelection": "model_autonomous",
        "modeDefault": "weak_default",
        "capabilities": list(CAPABILITY_KEYS),
        "route": route.to_trace(),
    }
    published_skills = (
        published_skill_ids_for_route(
            route.to_trace(),
            include_artifacts=GRANT_FREE_WRITE_TOOL in policy.allowed_tools,
        )
        if skills_available
        else ()
    )
    coach_submission = prompt_owner.coach_submission(extra_context)
    procedure_directory = (
        prompt_owner.render_procedure_directory(published_skills)
        if published_skills
        else ""
    )
    omitted, truncated, has_older = _history_fields(history_meta)
    system_prompt = prompt_owner.build_system_prompt()
    prompt_core = render_adaptive_prompt(
        user_input=user_input,
        history=tuple(
            {
                "role": str(item.get("role") or "user"),
                "content": str(item.get("content") or ""),
            }
            for item in history
        ),
        history_omitted=omitted,
        history_truncated=truncated,
        history_has_older=has_older,
        learning_context=learning_context_wire,
        central_workbench=(
            extra_context.get("centralWorkbench")
            if isinstance(extra_context, Mapping)
            and isinstance(extra_context.get("centralWorkbench"), Mapping)
            else None
        ),
        teaching_context=teaching_context,
        fact_wires=fact_wires,
        published_skills=published_skills,
        coach_submission=coach_submission,
    )
    tool_policy = _tool_policy_summary(policy, catalog, include_write_tools=True)
    policy_summary = _tool_policy_summary(policy, catalog, include_write_tools=False)
    digest_base = {
        "systemPrompt": _sha256_text(system_prompt),
        "adaptivePromptCore": _sha256_text(prompt_core),
        "history": _sha256_json(
            {
                "messages": [dict(item) for item in history],
                "omitted": omitted,
                "truncated": truncated,
                "hasOlder": has_older,
            }
        ),
        "learningContext": _sha256_json(learning_context_wire),
        "facts": _sha256_json(fact_wires),
        "teachingRoute": _sha256_json(teaching_context),
        "toolPolicy": _sha256_json(policy_summary),
        "procedureDirectory": _sha256_text(procedure_directory),
        "coachSubmission": _sha256_text(coach_submission or ""),
    }
    digests = {
        "systemPromptSha256": digest_base["systemPrompt"],
        "adaptivePromptCoreSha256": digest_base["adaptivePromptCore"],
        "historySha256": digest_base["history"],
        "learningContextSha256": digest_base["learningContext"],
        "factsSha256": digest_base["facts"],
        "teachingRouteSha256": digest_base["teachingRoute"],
        "toolPolicySha256": digest_base["toolPolicy"],
        "procedureDirectorySha256": digest_base["procedureDirectory"],
        "coachSubmissionSha256": digest_base["coachSubmission"],
        "modelInputSha256": _sha256_json(digest_base),
    }
    trace: dict[str, object] = {
        "schema": TRACE_SCHEMA,
        "harness": TeachingHarness.ADAPTIVE.value,
        "legacyFallback": {
            "harness": TeachingHarness.LEGACY.value,
            "default": True,
            "selector": (
                f"start_conversation_run(teaching_harness=...) or {HARNESS_ENV}"
            ),
        },
        "requestedMode": requested_mode.value,
        "modeDefault": "weak_default",
        "modeSelection": "model_autonomous",
        "capabilities": list(CAPABILITY_KEYS),
        "route": route.to_trace(),
        "publishedSkills": list(published_skills),
        "inputSources": {
            "currentRequest": "run.user_input",
            "history": "conversation.history",
            "learningContext": (
                "learning_context.to_wire"
                if learning_context_wire is not None
                else "not_provided"
            ),
            "facts": "app.services.agent.adaptive_harness_contract",
            "skills": "app.services.agent.skills.routing",
            "procedureDirectory": (
                "learning_profile.published_skill_ids_for_route"
                if published_skills
                else "not_provided"
            ),
            "coachReview": (
                "run.context.coachReview.submissionText"
                if coach_submission
                else "not_provided"
            ),
            "visualization": "app.services.explainer_visualization_plan",
            "toolPolicy": policy.source,
        },
        "factSummary": summarize_facts(envelopes),
        "facts": list(fact_wires),
        "policySource": policy.source,
        "toolPolicy": tool_policy,
        "visualization": {
            "owner": "app.services.explainer_visualization_plan",
            "contract": "VISUALIZATION_PROMPT",
            "required": True,
            "modelDecides": True,
        },
        "digests": digests,
    }
    run_context: dict[str, object] = {
        "history": dict(history_meta or {}),
        "teaching": teaching_context,
        "adaptiveTrace": trace,
    }
    if learning_context_wire is not None:
        run_context["learningContext"] = dict(learning_context_wire)
    return AdaptiveTurn(
        route=route,
        policy=policy,
        teaching_context=teaching_context,
        trace=trace,
        run_context=run_context,
    )


__all__ = [
    "ADAPTIVE_COMPATIBLE_SKILLS",
    "CAPABILITY_KEYS",
    "HARNESS_ENV",
    "MODE_DEFAULT_LABELS",
    "SECTION_ADAPTIVE_CAPABILITIES",
    "SECTION_FACT_PROVENANCE",
    "SECTION_VISUALIZATION_CONTRACT",
    "TRACE_SCHEMA",
    "AdaptiveTurn",
    "TeachingHarness",
    "adaptive_skill_route",
    "build_adaptive_turn",
    "build_fact_envelopes",
    "render_adaptive_prompt",
    "render_adaptive_request_prompt",
    "resolve_teaching_harness",
    "summarize_facts",
]
