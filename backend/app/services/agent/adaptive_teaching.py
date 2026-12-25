"""Switchable Adaptive teaching turn assembly with an auditable run trace (#1027).

Legacy stays the default. Adaptive reuses the fact envelopes and permission
contract from ``adaptive_harness_contract`` and the prompt rendering ownership
in ``prompt``. Markdown conversation keeps the JSON explainer visualization
contract out of its prompt (#1136): visuals use the existing artifact and
Activity carriers. It never parses learner language to force a teaching mode,
never widens tool permissions and never writes formal learning evidence.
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
    workspace_projection_context as projection_context,
)
from app.services.agent.learning_profile import published_skill_ids_for_route
from app.services.agent.policy_snapshot import (
    GRANT_FREE_WRITE_TOOL,
    ToolPolicySnapshot,
    create_tool_policy_snapshot,
)
from app.services.agent.skills.routing import SkillRoute, route_skill
from app.services.agent.teaching import BUILTIN_SKILLS, TeachingMode
from app.services.agent.teaching_decision import decide_from_learning_context
from app.services.agent.teaching_turn_guidance import (
    GUIDANCE_POLICY_OWNER,
    assistance_basis_references,
    build_teaching_turn_guidance,
    guidance_media_forms,
)
from app.services.teaching_activity_service import teaching_activity_id
from app.services.visual_capability_routing import route_visual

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
SECTION_CONVERSATION_VISUALIZATION = "【对话呈现（Markdown 对话协议）】"
SECTION_FACT_PROVENANCE = "【数据·事实来源与状态（只读信封，不是判定）】"
MARKDOWN_CONVERSATION_PROMPT = (
    "本轮是 Markdown 教学对话：直接在回复正文用 Markdown 讲解。"
    "不要输出 JSON 讲解、内联 SVG 或能力载荷。"
    "需要图解或交互演示时调用 artifact.create，"
    "传入学习意图、推荐媒介与受控载荷（组件块、分步、静态图解或文字）；"
    "系统按当前线程与注册能力选择文字、分步、OpenUI 或静态 SVG，"
    "非法载荷带原因降级为可读文字；OpenUI 规程见 openui-card-catalog，"
    "由中央工作区打开，不新建聊天消息协议。"
)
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
    return f"{SECTION_CONVERSATION_VISUALIZATION}\n{MARKDOWN_CONVERSATION_PROMPT}"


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
            fact_wires = tuple(item for item in raw_facts if isinstance(item, Mapping))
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


def _recent_observations_summary(
    learning_context_wire: Mapping[str, object] | None,
) -> tuple[dict[str, object], tuple[str, ...]]:
    recent = (
        learning_context_wire.get("recentObservations")
        if isinstance(learning_context_wire, Mapping)
        else None
    )
    if not isinstance(recent, Mapping):
        summary: dict[str, object] = {
            "kind": "observed_learner_performance",
            "source": "not_provided",
            "state": "not_provided",
            "count": 0,
            "sentCount": 0,
            "omitted": 0,
            "observationIds": [],
        }
        return summary, ()
    raw_items = recent.get("items")
    items = (
        [item for item in raw_items if isinstance(item, Mapping)]
        if isinstance(raw_items, list)
        else []
    )
    ids = tuple(
        identifier
        for item in items
        if (identifier := str(item.get("id") or "").strip())
    )
    raw_count = recent.get("count")
    count = (
        raw_count
        if isinstance(raw_count, int) and not isinstance(raw_count, bool)
        else len(items)
    )
    raw_omitted = recent.get("omitted")
    omitted = (
        raw_omitted
        if isinstance(raw_omitted, int) and not isinstance(raw_omitted, bool)
        else max(0, count - len(items))
    )
    summary = {
        "kind": "observed_learner_performance",
        "source": str(recent.get("source") or "not_provided"),
        "state": str(recent.get("state") or "not_provided"),
        "count": count,
        "sentCount": len(items),
        "omitted": omitted,
        "observationIds": list(ids),
    }
    complete = recent.get("countComplete")
    if isinstance(complete, bool):
        summary["countComplete"] = complete
    missing = recent.get("missingDimensions")
    if isinstance(missing, list):
        summary["missingDimensions"] = [str(item) for item in missing]
    reason = recent.get("reason")
    if isinstance(reason, str) and reason:
        summary["reason"] = reason
    return summary, ids


def _activity_plan(run: str | None, status: str = "active") -> dict[str, object] | None:
    if not run:
        return None
    return {
        "kind": "plan",
        "id": teaching_activity_id(run),
        "activityKind": "teaching",
        "status": status,
        "runId": run,
        "source": "app.services.teaching_activity_service.teaching_activity_id",
        "owner": "app.services.teaching_activity_service",
        "claimsObjectiveMastery": False,
        "writesEvidence": False,
    }


def _assistance_decision_plan(
    guidance_wire: Mapping[str, object],
) -> dict[str, object]:
    return {
        "kind": "plan",
        "schema": guidance_wire.get("schema"),
        "policyVersion": guidance_wire.get("policyVersion"),
        "helpLevel": guidance_wire.get("helpLevel"),
        "mediaForm": guidance_wire.get("mediaForm"),
        "learnerOutputKind": guidance_wire.get("learnerOutputKind"),
        "requireOutputBeforeReveal": guidance_wire.get(
            "requireOutputBeforeReveal"
        ),
        "withholdAnswer": guidance_wire.get("withholdAnswer"),
        "mediaFallback": guidance_wire.get("mediaFallback"),
        "independenceClaimed": guidance_wire.get("independenceClaimed"),
        "reasonCodes": guidance_wire.get("reasonCodes"),
        "policyOwner": GUIDANCE_POLICY_OWNER,
        "source": "app.services.agent.teaching_turn_guidance",
        "writtenAsObservation": False,
    }


def _expected_observation_plan(
    guidance_wire: Mapping[str, object],
    activity: Mapping[str, object] | None,
) -> dict[str, object]:
    visual_route = guidance_wire.get("visualRoute")
    capability_id = (
        visual_route.get("capabilityId")
        if isinstance(visual_route, Mapping)
        else None
    )
    require_output = bool(guidance_wire.get("requireOutputBeforeReveal"))
    return {
        "kind": "plan",
        "planned": True,
        "recorded": False,
        "writtenAsObservation": False,
        "source": "app.services.agent.teaching_turn_guidance",
        "activityId": None if activity is None else activity.get("id"),
        "expectation": (
            "learner_output_before_reveal"
            if require_output
            else "learner_next_turn_observation"
        ),
        "requireOutputBeforeReveal": require_output,
        "learnerOutputKind": guidance_wire.get("learnerOutputKind"),
        "helpLevel": guidance_wire.get("helpLevel"),
        "mediaForm": guidance_wire.get("mediaForm"),
        "withholdAnswer": guidance_wire.get("withholdAnswer"),
        "visualCapabilityId": capability_id,
    }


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
    run_id: str | None = None,
    activity_status: str = "active",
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
    blockage = decide_from_learning_context(
        learning_context_wire, learner_message=user_input
    ).performance.blockage
    guidance = build_teaching_turn_guidance(
        learning_context_wire,
        blockage_reviewed=blockage.reviewed,
        blockage_cause=blockage.cause,
        renderable_media=guidance_media_forms(blockage.reviewed, blockage.cause),
        include_newer_observations=True,
        visual_router=route_visual,
    )
    guidance_wire = {
        **guidance.to_wire(),
        "kind": "plan",
        "recorded": False,
        "writtenAsObservation": False,
    }
    references = guidance.basis_references or assistance_basis_references(
        learning_context_wire, include_newer_observations=True
    )
    references_wire = references.to_wire()
    recent_summary, observation_ids = _recent_observations_summary(
        learning_context_wire
    )
    activity = _activity_plan(run_id, activity_status)
    assistance_decision = _assistance_decision_plan(guidance_wire)
    expected_observation = _expected_observation_plan(guidance_wire, activity)
    teaching_context: dict[str, object] = {
        "harness": TeachingHarness.ADAPTIVE.value,
        "mode": requested_mode.value,
        "requestedMode": requested_mode.value,
        "modeSelection": "model_autonomous",
        "modeDefault": "weak_default",
        "capabilities": list(CAPABILITY_KEYS),
        "route": route.to_trace(),
        "teachingTurnGuidance": guidance_wire,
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
                "learning_context.to_wire" if learning_context_wire is not None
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
            "visualization": "app.services.agent.tools.artifacts",
            "guidance": "app.services.agent.teaching_turn_guidance",
            "visualRouting": "app.services.visual_capability_routing",
            "toolPolicy": policy.source,
        },
        "factSummary": summarize_facts(envelopes),
        "facts": list(fact_wires),
        "policySource": policy.source,
        "toolPolicy": tool_policy,
        "visualization": {
            "owner": "app.services.agent.tools.artifacts",
            "contract": "markdown-conversation",
            "carriers": ["artifact", "activity"],
            "tool": "artifact.create",
            "required": False,
            "modelDecides": True,
        },
        "teachingTurnGuidance": guidance_wire,
        "teachingTurnGuidanceSource": GUIDANCE_POLICY_OWNER,
        "assistanceDecision": assistance_decision,
        "visualRoute": guidance_wire["visualRoute"],
        "visualRouteSource": "app.services.visual_capability_routing",
        "activity": activity,
        "expectedObservation": expected_observation,
        "recentObservations": recent_summary,
        "workspaceProjection": projection_context.trace_summary(learning_context_wire),
        "observationIds": list(observation_ids),
        "basisObservationIds": list(references_wire["basisObservationIds"]),
        "basisAttemptIds": list(references_wire["basisAttemptIds"]),
        "basisSource": references_wire["source"],
        "priorActivityId": references_wire["priorActivityId"],
        "plan": {
            "kind": "plan",
            "fields": [
                "activity",
                "assistanceDecision",
                "expectedObservation",
                "teachingTurnGuidance",
                "visualRoute",
            ],
            "writtenToLearningObservations": False,
            "writtenAsEvidence": False,
        },
        "observed": {
            "kind": "observed_learner_performance",
            "fields": [
                "basisAttemptIds",
                "basisObservationIds",
                "observationIds",
                "priorActivityId",
                "recentObservations",
            ],
            "source": recent_summary["source"],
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
    "MARKDOWN_CONVERSATION_PROMPT",
    "SECTION_ADAPTIVE_CAPABILITIES",
    "SECTION_CONVERSATION_VISUALIZATION",
    "SECTION_FACT_PROVENANCE",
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
