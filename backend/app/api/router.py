"""The HTTP route table, split into "now" and "on first use".

Why a second tier at all: a router is imported once and then never again, so the
only thing this can buy is removing modules from the set a cold start pays for.
The measured numbers on this machine (WSL, ``import app.main``, warm caches) are
what the tier is calibrated against: the two deferred groups cost **~8 ms of
marginal import** (``app.api.desktop_config`` 5.7-6.5 ms, ``app.api.backups``
2.1-2.6 ms) out of ~580 ms, while ``app.main`` itself is dominated by
``fastapi`` and by the services the core routers share. A cumulative profile
line for ``app.api.desktop_config`` therefore overstates what deferring it saves:
most of that time is spent on modules a first-screen request needs anyway.

The tier stays because it is the cheap shape for the modules that really are
heavy and really are not first-screen (router bodies measured 17-48 ms each, and
a new non-first-screen router lands here by adding one line), and because the two
groups below cost nothing at ready time while their imports are no longer paid
by a process that may never receive such a request.

Deferring must not shrink the API:

* the core routers are included at import time, exactly as before;
* every deferred group is reachable through its declared prefix, and a test
  pins each declared prefix against that module's real routes;
* ``/openapi.json`` and the docs UI load every group first, so the document and
  the docs front end describe the same API as a synchronous table would.

The mechanism is a plain ASGI middleware (no ``BaseHTTPMiddleware``): after every
group is loaded it costs one dict truthiness check per request.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from importlib import import_module
from threading import RLock

from fastapi import APIRouter

from app.api.activities import router as activities_router
from app.api.agent import router as agent_router
from app.api.agent_actions import router as agent_actions_router
from app.api.agent_memory import router as agent_memory_router
from app.api.agent_usage import router as agent_usage_router
from app.api.artifacts import router as artifacts_router
from app.api.coach_reviews import router as coach_reviews_router
from app.api.documents import router as documents_router
from app.api.goals import router as goals_router
from app.api.learning_units import router as learning_units_router
from app.api.notes import router as notes_router
from app.api.objectives import router as objectives_router
from app.api.questions import router as questions_router
from app.api.recall import router as recall_router
from app.api.release import router as release_router
from app.api.review_sessions import router as review_sessions_router
from app.api.review_tasks import router as review_tasks_router
from app.api.self_tests import router as self_tests_router
from app.api.study_thread_entry import router as study_thread_entry_router
from app.api.study_threads import router as study_threads_router
from app.api.weakness import router as weakness_router
from app.api.workspaces import router as workspaces_router

API_PREFIX = "/api"

#: Paths whose answer describes the whole API. They force every deferred group
#: to load, so ``/openapi.json`` and ``/docs`` never list a partial table.
DOC_PATHS = frozenset({"/openapi.json", "/docs", "/redoc"})


@dataclass(frozen=True, slots=True)
class DeferredGroup:
    """One router group that is imported on first use.

    ``prefix`` is the public URL prefix a request must be under to trigger the
    load; ``module`` is imported only then, and its ``router`` is included under
    ``API_PREFIX`` so the final paths are the same as a synchronous include.
    """

    prefix: str
    module: str


#: Routers no first-screen read touches. Desktop configuration is opened from the
#: Agent panel and the settings screen; backups are opened from data management.
#: ``release`` is *not* here: its routes are spread over ``/review``,
#: ``/learning-units`` and ``/study-threads``, which are core surfaces.
DEFERRED_GROUPS: tuple[DeferredGroup, ...] = (
    DeferredGroup("/api/desktop", "app.api.desktop_config"),
    DeferredGroup("/api/backups", "app.api.backups"),
)

api_router = APIRouter(prefix=API_PREFIX)
for core_router in (
    documents_router,
    learning_units_router,
    questions_router,
    weakness_router,
    review_tasks_router,
    recall_router,
    activities_router,
    agent_router,
    agent_actions_router,
    agent_usage_router,
    agent_memory_router,
    notes_router,
    goals_router,
    review_sessions_router,
    self_tests_router,
    workspaces_router,
    artifacts_router,
    coach_reviews_router,
    study_threads_router,
    study_thread_entry_router,
    objectives_router,
    release_router,
):
    api_router.include_router(core_router)


def _under(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


class DeferredRouters:
    """Owns the deferred groups and loads each one exactly once.

    The target is the FastAPI application, not :data:`api_router`: including a
    router copies its routes, so a late include has to reach the app directly.
    ``before`` is the route a group must be inserted in front of (the SPA
    fallback, which matches every GET and would otherwise shadow a group that was
    included after it).
    """

    def __init__(
        self,
        target,
        groups: Sequence[DeferredGroup] = DEFERRED_GROUPS,
        *,
        before: object | None = None,
    ) -> None:
        self._target = target
        self._before = before
        self._pending = {group.prefix: group for group in groups}
        self._lock = RLock()
        self._loaded_callbacks: list[Callable[[], None]] = []

    def pending(self) -> tuple[str, ...]:
        """The prefixes not loaded yet, sorted (empty once everything is in)."""

        with self._lock:
            return tuple(sorted(self._pending))

    def on_loaded(self, callback: Callable[[], None]) -> None:
        """Run ``callback`` after a load (the app resets its OpenAPI cache there)."""

        with self._lock:
            self._loaded_callbacks.append(callback)

    def load_for(self, path: str) -> bool:
        """Load the group that owns ``path``, if any is still pending."""

        return self._load(lambda prefix: _under(path, prefix))

    def load_all(self) -> bool:
        """Load every pending group (used before answering API metadata)."""

        return self._load(lambda _prefix: True)

    def _load(self, predicate: Callable[[str], bool]) -> bool:
        with self._lock:
            if not self._pending:
                return False
            groups = [
                self._pending.pop(prefix)
                for prefix in list(self._pending)
                if predicate(prefix)
            ]
            if not groups:
                return False
            for group in groups:
                module = import_module(group.module)
                added = len(self._target.router.routes)
                self._target.include_router(module.router, prefix=API_PREFIX)
                self._place_before_fallback(added)
            callbacks = tuple(self._loaded_callbacks)
        for callback in callbacks:
            callback()
        return True

    def _place_before_fallback(self, first_added: int) -> None:
        """Move the routes just appended in front of the fallback route."""

        if self._before is None:
            return
        routes = self._target.router.routes
        added = routes[first_added:]
        if not added or self._before not in routes:
            return
        del routes[first_added:]
        at = routes.index(self._before)
        for offset, route in enumerate(added):
            routes.insert(at + offset, route)


class DeferredRoutesMiddleware:
    """Complete the route table just before the request is routed."""

    def __init__(self, app, *, registry: DeferredRouters) -> None:
        self.app = app
        self._registry = registry

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http":
            path = scope["path"]
            if path in DOC_PATHS:
                self._registry.load_all()
            else:
                self._registry.load_for(path)
        await self.app(scope, receive, send)


def install_deferred_routes(application, *, before: object | None = None) -> DeferredRouters:
    """Mount the deferred groups on ``application`` (called once, by ``main``).

    ``before`` is the fallback route the groups must precede; ``main`` passes its
    SPA catch-all, which matches every GET.
    """

    registry = DeferredRouters(application, before=before)
    application.add_middleware(DeferredRoutesMiddleware, registry=registry)
    return registry
