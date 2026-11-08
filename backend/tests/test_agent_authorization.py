"""authorizationRef: binding, single use, expiry, and every refusal reason."""

from __future__ import annotations

import pytest

from app.services.agent.authorization import AuthorizationError, AuthorizationService
from app.services.agent.memory_store import MemoryAgentStore
from tests.agent_support import MutableClock

SCOPE = {"runId": "run-1", "tool": "note.create", "fingerprint": "abc"}


def _service(clock: MutableClock) -> AuthorizationService:
    return AuthorizationService(MemoryAgentStore(), clock=clock, ttl_seconds=300)


def test_issued_grant_validates_for_its_binding() -> None:
    clock = MutableClock()
    service = _service(clock)
    grant = service.issue(run_id="run-1", action_category="note.create", scope=SCOPE)

    validated = service.validate(
        grant.ref, run_id="run-1", action_category="note.create", scope=dict(SCOPE)
    )

    assert validated.ref == grant.ref
    assert validated.consumed_at is None
    assert len(grant.ref) >= 32


def test_grant_is_single_use() -> None:
    clock = MutableClock()
    service = _service(clock)
    grant = service.issue(run_id="run-1", action_category="note.create", scope=SCOPE)

    consumed = service.consume(
        grant.ref, run_id="run-1", action_category="note.create", scope=dict(SCOPE)
    )
    assert consumed.consumed_at is not None

    with pytest.raises(AuthorizationError) as excinfo:
        service.consume(
            grant.ref, run_id="run-1", action_category="note.create", scope=dict(SCOPE)
        )
    assert excinfo.value.detail["reason"] == "consumed"


def test_expired_grant_is_refused() -> None:
    clock = MutableClock()
    service = _service(clock)
    grant = service.issue(run_id="run-1", action_category="note.create", scope=SCOPE)
    clock.advance(301)

    with pytest.raises(AuthorizationError) as excinfo:
        service.validate(
            grant.ref, run_id="run-1", action_category="note.create", scope=dict(SCOPE)
        )
    assert excinfo.value.detail["reason"] == "expired"
    assert excinfo.value.code == "AUTHORIZATION_REQUIRED"


def test_unknown_and_empty_references_are_refused() -> None:
    service = _service(MutableClock())
    with pytest.raises(AuthorizationError) as unknown:
        service.validate("nope", run_id="run-1", action_category="note.create")
    assert unknown.value.detail["reason"] == "unknown"

    with pytest.raises(AuthorizationError) as empty:
        service.validate("", run_id="run-1", action_category="note.create")
    assert empty.value.detail["reason"] == "missing"


def test_grant_cannot_be_replayed_against_another_run_or_action() -> None:
    clock = MutableClock()
    service = _service(clock)
    grant = service.issue(run_id="run-1", action_category="note.create", scope=SCOPE)

    with pytest.raises(AuthorizationError) as wrong_run:
        service.validate(
            grant.ref, run_id="run-2", action_category="note.create", scope=dict(SCOPE)
        )
    assert wrong_run.value.detail["reason"] == "run_mismatch"

    with pytest.raises(AuthorizationError) as wrong_action:
        service.validate(
            grant.ref, run_id="run-1", action_category="note.patch", scope=dict(SCOPE)
        )
    assert wrong_action.value.detail["reason"] == "category_mismatch"


def test_grant_scope_must_match_every_bound_key() -> None:
    clock = MutableClock()
    service = _service(clock)
    grant = service.issue(run_id="run-1", action_category="note.create", scope=SCOPE)

    with pytest.raises(AuthorizationError) as mismatched:
        service.validate(
            grant.ref,
            run_id="run-1",
            action_category="note.create",
            scope={**SCOPE, "fingerprint": "other"},
        )
    assert mismatched.value.detail["reason"] == "scope_mismatch"


def test_a_consumed_grant_is_not_revived_by_a_later_failure() -> None:
    clock = MutableClock()
    store = MemoryAgentStore()
    service = AuthorizationService(store, clock=clock)
    grant = service.issue(run_id="run-1", action_category="note.create", scope=SCOPE)

    service.consume(
        grant.ref, run_id="run-1", action_category="note.create", scope=dict(SCOPE)
    )
    # Simulate the dispatch failing afterwards: the grant stays spent.
    clock.advance(1)
    with pytest.raises(AuthorizationError):
        service.consume(
            grant.ref, run_id="run-1", action_category="note.create", scope=dict(SCOPE)
        )
