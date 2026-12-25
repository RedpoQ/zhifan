"""Start one agent run in a conversation (the one owner of that sequence).

Two entry points create a run — ``POST /agent/runs`` and the coach review's
``POST /agent/coach-reviews`` — and they must agree on what a run records, in what
order, and what is written when a step refuses. Keeping the sequence here (rather
than in each route) is what makes that true: the API layer validates its own
request shape and maps errors, and this module decides the run.

The order is load-bearing and mirrors the run's own contract:

1. **which provider runs** is decided by ``settings_service`` (never
   ``profiles[0]``), and a run with no usable provider fails here, before any
   conversation, run or message exists;
2. the conversation is read or created, and **the transcript is read before the
   current question is written** — that is what keeps it from appearing twice;
3. the teaching route is frozen into the run's context (requested mode, effective
   mode, chosen skill), so a later reader sees why this run behaved as it did; the
   optional Adaptive entry freezes its own model-visible inputs and trace instead;
4. ``create_run`` is the store's exclusive insert: one conversation has at most
   one active run, and the second send is refused with ``CONVERSATION_BUSY`` before
   the user's message is appended;
5. the user's message is part of that same insert, not a follow-up write: a run
   exists with the turn that names it or not at all. A command that must send
   once passes the receipt it cannot repeat (``unique_ref``), and the store
   refuses the insert when that receipt already landed — the only place where
   "has this already gone out" is decided from a state no other writer can move;
6. the run is handed to the adapter only after that write committed.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence

from app.services.agent.adaptive_teaching import (
    TeachingHarness,
    build_adaptive_turn,
    resolve_teaching_harness,
)
from app.services.agent.agent_store import (
    RUN_INPUT_REF_KIND,
    MessageRefKey,
    RunRecord,
)
from app.services.agent.learning_context import (
    LearningContext,
    MaterialContext,
    ThreadContext,
)
from app.services.agent.policy_snapshot import tools_for_turn
from app.services.agent.run_service import AgentError, RunService
from app.services.agent.runtime_adapter import RuntimeAdapter
from app.services.agent.settings_service import (
    REASON_NO_ACTIVE_PROVIDER,
    REASON_NO_CREDENTIAL,
    REASON_NO_PROFILE,
)
from app.services.agent.skills.routing import route_skill
from app.services.agent.teaching import (
    COMPATIBLE_SKILLS,
    TeachingMode,
    effective_teaching_mode,
)
from app.services.agent.teaching_decision_signals import detect_learner_control
from app.services.agent.usage_service import ProfileNotConfigured
from app.services.agent.wiring import AgentServices

logger = logging.getLogger(__name__)


def start_conversation_run(
    *,
    services: AgentServices,
    adapter: RuntimeAdapter,
    conversation_id: str | None,
    user_input: str,
    teaching_mode: str | None = None,
    teaching_harness: str | TeachingHarness | None = None,
    profile_id: str | None = None,
    learning: LearningContext | None = None,
    thread: ThreadContext | None = None,
    global_scope: bool = False,
    extra_context: Mapping[str, object] | None = None,
    user_refs: Sequence[Mapping[str, object]] = (),
    unique_ref: MessageRefKey | None = None,
    require_auth_ready: bool = False,
) -> RunRecord:
    """Create, record and hand off one run. Raises :class:`AgentError` on refusal.

    ``extra_context`` is merged into the run's context after the standard blocks
    (history, teaching, learning context). It is never taken from a client
    verbatim: callers build it from their own reads (such as the coach review's
    marker) or from strict bounded validation (``centralWorkbench`` bound to the
    authorized thread in ``agent_context_request.central_workbench``).

    ``require_auth_ready`` closes the last window a caller cannot close itself: a
    provider whose credential is missing or unreadable passes ``profiles.snapshot``
    (that only validates shape) and fails much later, when the runtime delivers the
    credential — after the run and its message already exist. A command that must
    fail *before* writing anything (the coach review) asks for the readiness
    judgement here, in the same place the provider is selected. The ordinary run
    entry keeps its historical behaviour and does not pass it.

    ``unique_ref`` is the receipt of a command that must deliver once (the explain
    dispatch). It is judged inside the store's write transaction, together with
    the run and its message, so a caller that read "not sent yet" before another
    caller wrote that receipt is refused with ``DeliveryAlreadyMade`` — and that
    one finished run also stops being an active-run conflict, which is exactly the
    window a check taken outside the write leaves open.
    """

    selected_profile = profile_id or _selected_provider(services)
    if require_auth_ready:
        _require_auth_ready(services, selected_profile)
    snapshot = services.profiles.snapshot(selected_profile)
    if conversation_id:
        conversation = services.conversations.get(conversation_id)
    else:
        conversation = services.conversations.create(title=user_input[:60])
    history = services.conversations.history_for_prompt(conversation.id)

    requested_mode = TeachingMode(teaching_mode or TeachingMode.GUIDED)
    learner_control = detect_learner_control(user_input)
    runtime_kind = str(getattr(adapter, "kind", "unknown"))
    supports_native_skills = bool(getattr(adapter, "supports_native_skills", False))
    selected_tools = (
        ()
        if runtime_kind == "dsh" and not supports_native_skills
        else tools_for_turn(
            services.catalog,
            read_only=not learner_control.practice_allowed,
        )
    )
    runs: RunService = services.runs
    identifier = runs.new_run_id()
    adaptive = resolve_teaching_harness(teaching_harness) is TeachingHarness.ADAPTIVE
    if adaptive:
        activity_status = _record_teaching_activity(
            services, identifier, user_input=user_input, learning=learning
        )
        adaptive_turn = build_adaptive_turn(
            requested_mode=requested_mode,
            user_input=user_input,
            history=history.messages,
            history_meta=history.to_wire(),
            learning_context_wire=None if learning is None else learning.to_wire(),
            catalog=services.catalog,
            runtime_kind=runtime_kind,
            selected_tools=selected_tools,
            authorized_material=_authorized_material(learning),
            authorized_thread_id=None if thread is None else thread.id,
            authorized_thread_revision=None if thread is None else thread.revision,
            authorized_global_scope=global_scope,
            skills_available=(
                runtime_kind != "native"
                and not (runtime_kind == "dsh" and not supports_native_skills)
            ),
            extra_context=extra_context,
            run_id=identifier,
            activity_status=activity_status,
        )
        run_context = adaptive_turn.run_context
    else:
        effective_mode = effective_teaching_mode(requested_mode, user_input)
        skill_route = route_skill(
            mode=effective_mode,
            learner_request=user_input,
            facts={},
            compatible=COMPATIBLE_SKILLS[effective_mode],
            agent_selects=supports_native_skills,
        )
        teaching_context: dict[str, object] = {
            "mode": effective_mode.value,
            "requestedMode": requested_mode.value,
            "route": skill_route.to_trace(),
        }
        if skill_route.selected is not None:
            teaching_context["skill"] = skill_route.selected
        run_context = {
            "history": history.to_wire(),
            "teaching": teaching_context,
        }
        if learning is not None:
            run_context["learningContext"] = learning.to_wire()
    for key, value in (extra_context or {}).items():
        run_context[key] = value

    user_message = services.conversations.message(
        conversation.id,
        role="user",
        content=user_input,
        refs=(
            {
                "kind": RUN_INPUT_REF_KIND,
                "runId": identifier,
                **(
                    {
                        key: value
                        for key, value in learning.stamp().items()
                        if value is not None
                    }
                    if learning is not None
                    else {}
                ),
            },
            *user_refs,
        ),
    )
    try:
        record = runs.create_run(
            run_id=identifier,
            conversation_id=conversation.id,
            user_input=user_input,
            runtime_kind=runtime_kind,
            config=snapshot,
            context=run_context,
            selected_tools=selected_tools,
            authorized_material=_authorized_material(learning),
            authorized_thread_id=None if thread is None else thread.id,
            authorized_thread_revision=None if thread is None else thread.revision,
            authorized_global_scope=global_scope,
            user_message=user_message,
            unique_ref=unique_ref,
        )
    except Exception:
        if adaptive:
            try:
                services.teaching_activities.abandon(run_id=identifier)
            except Exception:
                logger.exception(
                    "teaching activity cleanup failed: run %s", identifier
                )
        raise
    return runs.start_run(
        record.id,
        adapter=adapter,
        conversation=history.messages,
    )


def _record_teaching_activity(
    services: AgentServices,
    run_id: str,
    *,
    user_input: str,
    learning: LearningContext | None,
) -> str:
    """Record the Adaptive run's teaching Activity before its run is created.

    A refused link is logged instead of blocking the learner's turn, and the
    returned status names what was actually recorded rather than assuming
    ``active``.
    """

    ledger = services.teaching_activities
    material = None if learning is None else learning.material
    resources: list[dict[str, object]] = []
    if material is not None:
        revision = material.content_revision_id or None
        resources.append(
            {"kind": "document", "id": material.document_id, "revision": revision}
        )
        resources.append(
            {"kind": "reading", "id": material.learning_unit_id, "revision": revision}
        )
    goal_ids = [] if learning is None or learning.goal is None else [learning.goal.id]
    try:
        activity = ledger.ensure(
            run_id=run_id,
            title=user_input.strip()[:60] or None,
            resources=resources,
            goal_ids=goal_ids,
        )
    except Exception:
        logger.exception("teaching activity was not recorded for run %s", run_id)
        return "planned"
    status = activity.get("status")
    return status if isinstance(status, str) and status else "planned"


def _selected_provider(services: AgentServices) -> str:
    """The provider this run uses, or the reason there is none.

    One rule decides it (``settings_service.resolve_selection``): the stored active
    provider, else the only candidate, else a visible refusal. It is never
    ``profiles[0]`` — that made "which provider runs" depend on the alphabetical
    order of ids, which no user can explain or control.
    """

    rule = services.settings.selection(
        [profile.profile_id for profile in services.profiles.list()]
    )
    if rule.reason == REASON_NO_PROFILE:
        raise ProfileNotConfigured(
            "no provider profile is configured for agent runs",
            detail={"reason": REASON_NO_PROFILE},
        )
    if rule.selected_provider_id is None:
        raise ProfileNotConfigured(
            "no provider is selected; choose one in the Agent settings",
            detail={"reason": REASON_NO_ACTIVE_PROVIDER},
        )
    return rule.selected_provider_id


def _require_auth_ready(services: AgentServices, profile_id: str) -> None:
    """Refuse a provider that is selected but cannot authenticate, before writing.

    One judgement for everyone who asks: ``ProviderConfigService.auth_readiness``
    (the same answer the capability endpoint, the provider list and ``model_access``
    give). A local keyless provider is ready; a remote one without a readable
    credential is not.
    """

    readiness = services.providers.auth_readiness(profile_id)
    if readiness.ready:
        return
    raise ProfileNotConfigured(
        "the selected provider has no usable credential; finish its setup in the "
        "Agent settings",
        detail={
            "reason": REASON_NO_CREDENTIAL,
            "providerId": profile_id,
            "authStatus": readiness.auth_status,
        },
    )


def _authorized_material(learning: LearningContext | None) -> MaterialContext | None:
    """Only the excerpt whose revision and fingerprint the server verified."""

    return None if learning is None else learning.material


__all__ = ["AgentError", "start_conversation_run"]
