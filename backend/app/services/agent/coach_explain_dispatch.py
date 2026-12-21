"""Deliver an accepted "explain one step" recommendation exactly once (#390).

Accepting an ``explain_step`` recommendation and *sending* it are two commands,
because they fail differently. The acceptance is a committed receipt that must
survive a crash; the send is a run that can fail for reasons the learner retries
(a model that is not configured yet, a coach that is still answering). Keeping
them apart is what makes "接受成功、发送失败" a state the product can show and the
learner can act on, instead of a button that reports ``already_applied`` and can
never send anything again.

The order is the whole contract:

1. **the send fact is read first.** The dispatch command's own ref on the user
   message it wrote (``coach_recommendation_explain_run``) is what makes a retry a
   replay: it finds the run the first attempt started and returns its id, so a
   second click cannot produce a second run, a second message or a second answer.
2. **the prompt comes from the committed receipt**, never from the request. The
   client names a recommendation; the study-thread owner decides what it said.
3. **the send is the ordinary run command** (``start_conversation_run``), with
   ``require_auth_ready=True`` so a provider that cannot authenticate refuses
   *before* a run or a message exists. A refused send therefore writes nothing and
   the same recommendation stays sendable.

Concurrency rests on two facts, both decided inside the store's write
transaction: one conversation has at most one active run, and the send receipt is
re-read there before a run is inserted. The active-run rule alone is not enough —
the run that wrote the receipt can finish before the second send inserts, and then
nothing blocks it (#399). The second send therefore gets ``already_applied`` with
the same run id: the receipt it missed is found by the transaction that would have
written the duplicate.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.services import study_thread_coach_recommendation as coach_recommendation
from app.services.agent import coach_review
from app.services.agent.agent_store import MessageRefKey
from app.services.agent.run_command import start_conversation_run
from app.services.agent.run_service import DeliveryAlreadyMade
from app.services.agent.runtime_adapter import RuntimeAdapter, RuntimeUnavailable
from app.services.agent.settings_service import REASON_NO_RUNTIME
from app.services.agent.teaching import TeachingMode
from app.services.agent.wiring import AgentServices
from app.services.study_thread_common import (
    ALREADY_APPLIED,
    APPLIED,
    readable_thread_connection,
)


class _NoRuntime(RuntimeUnavailable):
    """No runtime adapter in this process (``MODEL_NOT_CONFIGURED`` + reason)."""

    detail = {"reason": REASON_NO_RUNTIME}


def dispatch_explain(
    services: AgentServices,
    thread_id: str,
    recommendation_id: str,
    *,
    extra_context: Mapping[str, object] | None = None,
) -> dict[str, Any]:
    """Send the accepted explain prompt once; later calls replay that run."""

    db_path = services.context.db_path
    delivery = coach_recommendation.explain_delivery(
        thread_id, recommendation_id, db_path=db_path
    )
    with readable_thread_connection(db_path) as conn:
        replayed = coach_recommendation.dispatched_explain_run(
            conn,
            conversation_id=delivery["conversationId"],
            recommendation_id=delivery["recommendationId"],
        )
    if replayed is not None:
        return _result(ALREADY_APPLIED, delivery, replayed)
    try:
        record = start_conversation_run(
            services=services,
            adapter=_adapter(services),
            conversation_id=delivery["conversationId"],
            user_input=delivery["prompt"],
            # The same teaching route a coach review takes: this is the coach
            # explaining the learner's own step, not a free-form question.
            teaching_mode=TeachingMode.GUIDED.value,
            user_refs=(
                coach_review.explain_run_ref(
                    recommendation_id=delivery["recommendationId"],
                    thread_id=delivery["threadId"],
                ),
            ),
            # Judged inside the store's write, so a receipt another call committed
            # after the read above refuses this insert instead of starting a second
            # run.
            unique_ref=MessageRefKey(
                kind=coach_review.EXPLAIN_RUN_REF_KIND,
                key="recommendationId",
                value=delivery["recommendationId"],
            ),
            extra_context=extra_context,
            require_auth_ready=True,
        )
    except DeliveryAlreadyMade as exc:
        # The receipt this call missed is committed: replay its run.
        return _result(ALREADY_APPLIED, delivery, exc.run_id)
    return _result(APPLIED, delivery, record.id)


def _adapter(services: AgentServices) -> RuntimeAdapter:
    adapter = services.runtimes.get(None)
    if adapter is None:
        raise _NoRuntime(
            "no agent runtime is configured; DSH integration is not authorized yet"
        )
    return adapter


def _result(
    status: str, delivery: dict[str, str], run_id: str | None
) -> dict[str, Any]:
    return {
        "status": status,
        "threadId": delivery["threadId"],
        "recommendationId": delivery["recommendationId"],
        "conversationId": delivery["conversationId"],
        "runId": run_id,
    }


__all__ = ["dispatch_explain"]
