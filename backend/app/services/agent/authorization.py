"""authorizationRef: issue, validate, spend once.

The model can only echo a reference; the reference itself grants nothing. What
grants an operation is a row the control layer wrote when the user confirmed a
specific proposal, bound to:

* the run,
* the action category (``note.create``, ``note.patch``, …),
* the scope (target resource id and expected revision),
* an expiry.

Properties enforced here and tested:

* unknown / expired / already spent / mismatched references are refused;
* a grant is single use — :meth:`AuthorizationService.consume` is a
  compare-and-set in the store, so two concurrent dispatches cannot both win;
* a failure after consumption does not resurrect the grant. The user confirms
  again. That is the fail-closed direction.

Scope of the protection: this is in-application intent control. It does not
defend against another process running as the same OS user, and no document or
UI claim may say it does.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe

from app.services.agent.agent_store import AgentStore, GrantRecord, WriteTransaction
from app.services.agent.run_service import AgentError

DEFAULT_TTL_SECONDS = 300
MIN_REF_BYTES = 32


class AuthorizationError(AgentError):
    code = "AUTHORIZATION_REQUIRED"


@dataclass(frozen=True, slots=True)
class AuthorizationRequest:
    run_id: str
    action_category: str
    scope: Mapping[str, object]


def _scope_matches(grant_scope: Mapping[str, object], scope: Mapping[str, object]) -> bool:
    """Every bound key must match exactly; the grant defines the binding."""

    for key, expected in grant_scope.items():
        if key not in scope or scope[key] != expected:
            return False
    return True


class AuthorizationService:
    def __init__(
        self,
        store: AgentStore,
        *,
        clock: Callable[[], datetime] | None = None,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        ref_factory: Callable[[], str] | None = None,
    ) -> None:
        self._store = store
        self._clock = clock or (lambda: datetime.now(UTC))
        self._ttl = timedelta(seconds=ttl_seconds)
        self._new_ref = ref_factory or (lambda: token_urlsafe(MIN_REF_BYTES))

    @property
    def ttl_seconds(self) -> float:
        """How long one confirmation stays usable.

        The owner of that number is this service, because it is what the issued
        grant honours. A caller that has to bound *waiting for* a decision reads
        it here instead of declaring a second window of its own (``#149`` R-03/
        R-04: the panel may not wait longer than the confirmation it produces).
        """

        return self._ttl.total_seconds()

    def issue(
        self,
        *,
        run_id: str,
        action_category: str,
        scope: Mapping[str, object] | None = None,
        transaction: WriteTransaction | None = None,
    ) -> GrantRecord:
        if not run_id:
            raise AuthorizationError("a grant needs a run")
        if not action_category:
            raise AuthorizationError("a grant needs an action category")
        now = self._clock()
        record = GrantRecord(
            ref=self._new_ref(),
            run_id=run_id,
            action_category=action_category,
            scope=dict(scope or {}),
            issued_at=now,
            expires_at=now + self._ttl,
            consumed_at=None,
        )
        return (self._store if transaction is None else transaction).put_grant(record)

    def validate(
        self,
        ref: str,
        *,
        run_id: str,
        action_category: str,
        scope: Mapping[str, object] | None = None,
    ) -> GrantRecord:
        if not isinstance(ref, str) or not ref:
            raise AuthorizationError(
                "an authorization reference is required", detail={"reason": "missing"}
            )
        grant = self._store.get_grant(ref)
        if grant is None:
            raise AuthorizationError(
                "unknown authorization reference", detail={"reason": "unknown"}
            )
        if grant.consumed_at is not None:
            raise AuthorizationError(
                "authorization already used", detail={"reason": "consumed"}
            )
        if grant.expires_at <= self._clock():
            raise AuthorizationError(
                "authorization expired", detail={"reason": "expired"}
            )
        if grant.run_id != run_id:
            raise AuthorizationError(
                "authorization belongs to another run",
                detail={"reason": "run_mismatch"},
            )
        if grant.action_category != action_category:
            raise AuthorizationError(
                "authorization is for another action",
                detail={"reason": "category_mismatch", "expected": grant.action_category},
            )
        if not _scope_matches(grant.scope, dict(scope or {})):
            raise AuthorizationError(
                "authorization does not match this target",
                detail={"reason": "scope_mismatch"},
            )
        return grant

    def consume(
        self,
        ref: str,
        *,
        run_id: str,
        action_category: str,
        scope: Mapping[str, object] | None = None,
    ) -> GrantRecord:
        """Validate, then spend. Raises when the grant is not usable."""

        self.validate(
            ref, run_id=run_id, action_category=action_category, scope=scope
        )
        consumed = self._store.consume_grant(ref, now=self._clock())
        if consumed is None:
            # Lost a race with a concurrent dispatch of the same grant.
            raise AuthorizationError(
                "authorization already used", detail={"reason": "consumed"}
            )
        return consumed


__all__ = [
    "DEFAULT_TTL_SECONDS",
    "AuthorizationError",
    "AuthorizationRequest",
    "AuthorizationService",
]
