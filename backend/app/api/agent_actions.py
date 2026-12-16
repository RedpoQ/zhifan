"""Read-only action recovery projection routes for one agent run.

Kept out of ``app/api/agent.py`` because that module sits at its registered size
ceiling and this surface only reads: the handler resolves the assembled services,
re-reads the run and its persisted events through their owners, and returns the
commitment phases derived by ``app.services.agent.action_recovery``. The two
codes this read can answer are mapped locally for the same reason the usage
routes do it; the full frozen code-to-status table stays owned by the run API.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.services.agent.action_recovery import project_run_actions
from app.services.agent.run_service import AgentError, RunLimits
from app.services.agent.wiring import AgentUnavailable, get_services

router = APIRouter(tags=["agent"])

_ERROR_STATUS: dict[str, int] = {
    "RESOURCE_NOT_FOUND": 404,
    "SOURCE_UNAVAILABLE": 503,
}

_MAX_EVENTS = RunLimits().max_events + 1


def _http_error(exc: AgentError) -> HTTPException:
    code = getattr(exc, "code", "SOURCE_UNAVAILABLE")
    body: dict[str, object] = {"code": code, "message": str(exc)}
    body.update(getattr(exc, "detail", {}) or {})
    return HTTPException(status_code=_ERROR_STATUS.get(code, 500), detail=body)


@router.get("/agent/runs/{run_id}/actions")
def list_run_actions(run_id: str) -> dict[str, object]:
    """Return each proposal's draft / pending-confirmation / committed phase."""

    try:
        services = get_services()
    except AgentUnavailable as exc:
        raise _http_error(exc) from exc
    try:
        record = services.runs.get_run(run_id)
    except AgentError as exc:
        raise _http_error(exc) from exc
    events = services.store.list_events(run_id, after_seq=0, limit=_MAX_EVENTS)
    return project_run_actions(run=record, events=events, catalog=services.catalog)


__all__ = ["router"]
