"""What a run command can refuse with.

Split out of ``run_service`` so that file stays inside its registered size
ceiling (gate G11). Nothing here has behaviour beyond the frozen ``code`` a
caller maps to an HTTP status: the runs that raise these errors, and the order
they are judged in, stay with their owners (``run_service`` for the run state
machine, ``run_command`` for a send, ``agent_store`` for the write itself).
``run_service`` imports and re-exports every name here, so no existing import
site moves.
"""

from __future__ import annotations

from typing import Mapping


class AgentError(RuntimeError):
    code = "SOURCE_UNAVAILABLE"

    def __init__(self, message: str, *, detail: Mapping[str, object] | None = None) -> None:
        super().__init__(message)
        self.detail = dict(detail or {})


class RunNotFound(AgentError):
    code = "RESOURCE_NOT_FOUND"


class ConversationBusy(AgentError):
    """This conversation already has an active run.

    Two answers in flight for one conversation would interleave their message
    ``seq`` (``user A, user B, assistant B, assistant A``), and the next prompt
    attaches each answer to the wrong question. The refusal is a store-level
    compare-and-set: it is the run owner's rule, not a UI guard.
    """

    code = "CONVERSATION_BUSY"


class DeliveryAlreadyMade(AgentError):
    """This send already happened; the caller replays its run instead of resending.

    The refusal comes from the store's own write transaction: the receipt another
    delivery committed is read in the same transaction that would have inserted
    the second run. A read taken before that write cannot see it, and the
    conversation's active-run rule cannot refuse it once that first run finished.
    """

    code = "IDEMPOTENCY_CONFLICT"

    def __init__(
        self,
        message: str,
        *,
        run_id: str | None = None,
        detail: Mapping[str, object] | None = None,
    ) -> None:
        super().__init__(message, detail=detail)
        self.run_id = run_id


class RunNotActive(AgentError):
    """The run finished, so no further work is allowed."""

    code = "RUN_CANCELLED"


class RunInterrupted(RunNotActive):
    """The run ended because the application restarted, not because anyone cancelled it.

    Reporting ``RUN_CANCELLED`` here would tell the user (and any log reader) that
    they stopped the run themselves. The run state is ``interrupted``; the code has
    to say the same thing. It subclasses :class:`RunNotActive` so every existing
    ``except RunNotActive`` site keeps catching it.
    """

    code = "RUN_INTERRUPTED"


class RunBudgetExceeded(AgentError):
    # Same wire code as any other interrupted run: one literal owner.
    code = RunInterrupted.code


class InvalidTransition(AgentError):
    code = "STALE_CONTEXT"


__all__ = [
    "AgentError",
    "ConversationBusy",
    "DeliveryAlreadyMade",
    "InvalidTransition",
    "RunBudgetExceeded",
    "RunInterrupted",
    "RunNotActive",
    "RunNotFound",
]
