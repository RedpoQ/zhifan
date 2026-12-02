"""The deferred router tier must not shrink the API.

What these tests prove:

* the core routers are in the table at import time, and the deferred ones are
  not (that is the whole saving);
* every declared deferred prefix really owns the routes of its module, so a
  request for one of those paths triggers the load instead of 404ing;
* the first request under a deferred prefix makes the group reachable, and
  loading twice includes the same group once;
* ``/openapi.json`` (and therefore ``/docs``) loads every group first, so the
  document describes the same API a synchronous table would, including after a
  schema had already been generated.
"""

from __future__ import annotations

import threading
from importlib import import_module

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.router import (
    API_PREFIX,
    DEFERRED_GROUPS,
    DeferredRouters,
    api_router,
    install_deferred_routes,
)


def _full(route_path: str) -> str:
    """The public path of a route of a deferred module (include prefix + path)."""

    return f"{API_PREFIX}{route_path}"


def _under(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


def _route_paths(routes, prefix: str = "") -> list[str]:
    """Every registered path, walking the included-router wrappers.

    This FastAPI version keeps an included router as one entry with no ``path``
    of its own and applies the include prefix while matching, so a flat
    ``route.path`` scan finds nothing and would make every assertion below
    vacuous. The wrapper carries its own prefix; walk it explicitly.
    """

    paths: list[str] = []
    for route in routes:
        path = getattr(route, "path", None)
        if path is not None:
            paths.append(prefix + path)
            continue
        included = getattr(route, "original_router", None)
        if included is not None:
            context = getattr(route, "include_context", None)
            extra = getattr(context, "prefix", "") or ""
            # Not ``included.prefix``: a router applies its own prefix to the
            # paths it registers, so the include context is the only extra.
            paths.extend(_route_paths(included.routes, prefix + extra))
    return paths


def _app_paths(app: FastAPI) -> set[str]:
    return set(_route_paths(app.router.routes))


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(api_router)
    registry = install_deferred_routes(app)
    registry.on_loaded(lambda: setattr(app, "openapi_schema", None))
    return app


class _RecordingTarget:
    """Stands in for a FastAPI app: counts includes and holds the route list."""

    def __init__(self) -> None:
        self.router = _RecordingRouter()
        self.included: list[str] = []

    def include_router(self, router, prefix: str = "") -> None:
        self.included.append(prefix)
        self.router.routes.append(router)


class _RecordingRouter:
    def __init__(self) -> None:
        self.routes: list[object] = []


def test_core_routers_are_in_the_import_time_table() -> None:
    paths = set(_route_paths(api_router.routes))
    assert "/api/documents" in paths
    assert "/api/agent/capability" in paths
    for group in DEFERRED_GROUPS:
        assert not [path for path in paths if _under(path, group.prefix)]


def test_each_deferred_prefix_owns_its_module_routes() -> None:
    for group in DEFERRED_GROUPS:
        router = import_module(group.module).router
        paths = _route_paths(router.routes)
        assert paths, f"{group.module} registers no routes"
        for path in paths:
            assert _under(_full(path), group.prefix), (
                f"{group.module} route {path} is outside the declared prefix {group.prefix}"
            )


def test_first_request_under_a_deferred_prefix_makes_it_reachable() -> None:
    app = _app()
    client = TestClient(app)
    before = _app_paths(app)

    assert client.get("/api/desktop/config/status").status_code != 404
    after = _app_paths(app)

    assert "/api/desktop/config/status" in after
    assert "/api/desktop/config/status" not in before
    assert "/api/backups" not in after, "an unrelated group stays deferred"


def test_backups_group_answers_after_its_first_request(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ZHIFAN_IPC_DATA_DIR", str(tmp_path / "data"))
    client = TestClient(_app())

    assert client.get("/api/backups").status_code == 200
    assert client.get("/api/backups").status_code == 200


def test_a_fallback_registered_first_does_not_shadow_a_deferred_group() -> None:
    """The SPA catch-all matches every GET, so order decides reachability.

    ``main`` registers the fallback while ``frontend/dist`` exists and installs
    the deferred groups after it; a group appended behind the fallback would be
    unreachable and the fallback would answer ``404 API route not found``.
    """

    app = FastAPI()
    app.include_router(api_router)

    @app.get("/{full_path:path}")
    async def fallback(full_path: str):
        return {"fallback": full_path}

    fallback_route = app.router.routes[-1]
    install_deferred_routes(app, before=fallback_route)
    client = TestClient(app)

    assert client.get("/api/desktop/config/status").status_code == 200
    assert client.get("/api/agent/capability").status_code == 200
    assert client.get("/some-spa-route").json() == {"fallback": "some-spa-route"}


def test_openapi_loads_every_group_and_matches_the_eager_table() -> None:
    app = _app()
    paths = set(TestClient(app).get("/openapi.json").json()["paths"])
    for group in DEFERRED_GROUPS:
        router = import_module(group.module).router
        for path in _route_paths(router.routes):
            assert _full(path) in paths, f"{path} missing from the OpenAPI document"

    eager = FastAPI()
    eager.include_router(api_router)
    for group in DEFERRED_GROUPS:
        eager.include_router(import_module(group.module).router, prefix=API_PREFIX)
    assert paths == set(eager.openapi()["paths"])


def test_schema_cache_is_dropped_when_a_group_lands() -> None:
    app = _app()
    early = app.openapi()
    assert "/api/desktop/config" not in early["paths"]

    app.router  # noqa: B018 - the app must be built before the middleware runs
    registry = DeferredRouters(app)
    registry.on_loaded(lambda: setattr(app, "openapi_schema", None))
    registry.load_all()

    late = app.openapi()
    assert "/api/desktop/config" in late["paths"]


def test_concurrent_loads_include_a_group_once() -> None:
    target = _RecordingTarget()
    registry = DeferredRouters(target)
    barrier = threading.Barrier(2)
    results: list[bool] = []

    def load() -> None:
        barrier.wait(10)
        results.append(registry.load_all())

    threads = [threading.Thread(target=load) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)

    assert sorted(results) == [False, True]
    assert len(target.included) == len(DEFERRED_GROUPS)
    assert registry.pending() == ()
