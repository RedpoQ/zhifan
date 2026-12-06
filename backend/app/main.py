import logging
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.routing import APIRoute
from starlette.staticfiles import StaticFiles

from app.api.router import api_router, install_deferred_routes
from app.models.schemas import HealthResponse
from app.services import desktop_config_service
from app.services.model_access import ModelUnavailable
from app.storage.history import SupersededScopeError
from app.storage.database import (
    get_default_database_path,
    guard_missing_database_startup,
    infer_data_dir_from_db_path,
    init_database,
)
from app.version import get_version
from app.static_paths import resolve_frontend_path

logger = logging.getLogger(__name__)

APP_SERVICE_NAME = "zhifan-backend"
VERSION_INFO = get_version()

app = FastAPI(
    title="zhifan-backend",
    version=VERSION_INFO["display_version"],
    description="Minimal FastAPI backend skeleton for Zhifan / Local Knowledge Studio.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:5174",
        "http://localhost:5174",
        "http://127.0.0.1:4173",
        "http://localhost:4173",
        "http://tauri.localhost",
        "https://tauri.localhost",
        "tauri://localhost",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.exception_handler(SupersededScopeError)
async def superseded_scope_handler(request, exc: SupersededScopeError):
    return JSONResponse(status_code=409, content={"detail": {
        "code": "CONTENT_REVISION_SUPERSEDED", "message": str(exc),
    }})


@app.exception_handler(ModelUnavailable)
async def model_unavailable_handler(request, exc: ModelUnavailable):
    """One shape for every "no model" answer: code + reason + message + entry.

    Living here (and not in each endpoint) is what keeps question generation,
    grounded AI tasks and document Q&A from drifting into three bodies; the
    service supplies the facts, this handler supplies the transport.
    """
    return JSONResponse(status_code=503, content={"detail": exc.body()})


app.include_router(api_router)


def _initialize_startup_database(db_path: Path) -> Path:
    """Keep desktop first-create from masking data in another known location."""
    if os.environ.get("ZHIFAN_DESKTOP_MODE") == "1":
        guard_missing_database_startup(db_path)
    return init_database(db_path)


def init_app_state() -> None:
    # ASGITransport does not run lifespan/startup hooks, so the IPC worker
    # calls this directly. HTTP and IPC must observe the same initialized state.
    db_path = get_default_database_path()
    _initialize_startup_database(db_path)
    # R1-005 phase 1: startup no longer reconciles review tasks. The weakness
    # queue is retired, so there is nothing to repair into existence — and a
    # read path must not write tasks even as a side effect of booting.
    #
    # Startup-only repair for the two-connection finalization crash window: a
    # document can sit at status='parsed' although its source file and
    # metadata.json are already complete. Recovery writes only documents.status
    # and only for rows with matching disk evidence; the read path never calls
    # it. Global failures (e.g. an unreachable database) propagate out of the
    # recovery function, so keep them from taking startup down here.
    try:
        from app.services.document_processor import recover_parsed_documents

        recovery = recover_parsed_documents(
            db_path=db_path,
            data_dir=infer_data_dir_from_db_path(db_path),
        )
        logger.info(
            "document startup recovery: scanned=%d advanced=%d skipped=%d failed=%d",
            recovery.scanned,
            recovery.advanced,
            recovery.skipped,
            recovery.failed,
        )
        for issue in recovery.issues:
            logger.info("document startup recovery: %s", issue)
    except Exception as exc:  # noqa: BLE001 - startup must not be blocked
        logger.warning("Document startup recovery failed at startup: %s", exc)
    # Agent services use the durable tables from migration 0004. The runtime
    # registry stays empty on purpose: a run fails with MODEL_NOT_CONFIGURED
    # until a real runtime is connected, instead of pretending FakeRuntime is
    # a provider. Startup is never blocked by this.
    services = None
    try:
        from app.services.agent.wiring import build_services, configure
        from app.services.agent_store_sqlite import build_store

        services = build_services(store=build_store(db_path), db_path=db_path)
        converged = services.runs.reconcile_after_restart()
        configure(services)
        if converged:
            logger.info("converged %s interrupted agent run(s)", len(converged))
    except Exception as exc:  # noqa: BLE001 - startup must not be blocked
        logger.warning("Agent service initialization failed at startup: %s", exc)
        services = None

    # Append-only runtime assembly hook: the composition above is built with an
    # empty runtime registry on purpose, so nothing above this line changes if
    # assembly fails. Assembly runs on its own thread and business readiness does
    # not wait for it: the DSH probes spawn the pinned harness, and their answer
    # decides whether the Agent can run, not whether the workspace is ready. A
    # successful assembly makes the DSH adapter (the only concrete runtime)
    # reachable through the existing RuntimeAdapter contract without a restart;
    # capability reports ``runtime_state=assembling`` while the thread runs and
    # ``runtime_state=unavailable`` if it fails.
    if services is not None:
        try:
            from app.services.agent.runtime_assembly import (
                start_persisted_runtime_assembly,
            )

            start_persisted_runtime_assembly(
                services,
                data_dir=infer_data_dir_from_db_path(db_path),
            )
        except Exception as exc:  # noqa: BLE001 - startup must not be blocked
            logger.warning("Agent runtime assembly could not be scheduled: %s", exc)

    if os.environ.get("ZHIFAN_DESKTOP_MODE") == "1":
        # The legacy-credential migration used to run inside the config read
        # path, so a GET wrote the secret store and config.json. It runs once
        # here instead, before the saved configuration is applied. A failure is
        # logged and never blocks startup: the read path keeps serving the
        # unmigrated value until the next attempt.
        #
        # Desktop mode only: outside it the saved desktop config is never
        # applied to this process, so there is nothing to migrate for it - and
        # a plain pytest run must not rewrite the user's own ~/.zhifan files.
        try:
            desktop_config_service.migrate_legacy_credentials()
        except Exception as exc:  # noqa: BLE001 - startup must not be blocked
            logger.warning("Desktop credential migration failed at startup: %s", exc)
        # The old llm section is a *migration source* from here on: one provider
        # row (and one copy of its credential) is created the first time, then the
        # agent_settings mark keeps every later start from importing it again - and
        # from resurrecting a provider the user deleted on purpose. Runs after the
        # credential migration above so it can read secrets.json, and never from a
        # request path (a GET must not write - invariant 4).
        try:
            from app.services.agent.legacy_provider_migration import (
                migrate_legacy_desktop_llm,
            )
            from app.services.agent.wiring import peek_services

            wired = peek_services()
            outcome = migrate_legacy_desktop_llm(
                db_path=db_path,
                providers=wired.providers if wired is not None else None,
            )
            logger.info("legacy desktop llm migration: %s", outcome.status)
        except Exception as exc:  # noqa: BLE001 - startup must not be blocked
            logger.warning("Legacy provider migration failed at startup: %s", exc)
        desktop_config_service.apply_saved_config_to_env()

    # One lightweight ``GET /models`` against the provider a run would use (#413).
    # It runs after the import above so a provider that was just migrated is asked
    # too, and on its own daemon thread: a refused or slow endpoint must not delay
    # startup, and the probe takes one shot (no retry loop). ``unknown`` stays the
    # answer when nothing is configured, so "not configured" and "configured but
    # refused" never collapse into one state.
    if services is not None:
        try:
            services.connectivity.start()
        except Exception as exc:  # noqa: BLE001 - startup must not be blocked
            logger.warning("Provider connectivity probe could not be scheduled: %s", exc)


@app.on_event("startup")
def _startup_init_database() -> None:
    init_app_state()


@app.on_event("shutdown")
def _shutdown_agent_runs() -> None:
    from app.services.agent.wiring import peek_services

    services = peek_services()
    if services is not None:
        services.runs.shutdown(reason="http-shutdown")


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        service=APP_SERVICE_NAME,
        version=VERSION_INFO["display_version"],
    )


# ---------------------------------------------------------------------------
# Static file serving for production mode (frontend/dist)
# ---------------------------------------------------------------------------

FRONTEND_DIST = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"


def _setup_static_serving() -> APIRoute | None:
    """Mount static files and the SPA fallback if frontend/dist exists.

    Returns the SPA catch-all route it registered (``None`` in API-only mode).
    Deferred API routers must be inserted *before* it: it matches every GET, so a
    router included after it would never be reached.
    """
    if not FRONTEND_DIST.is_dir():
        logger.warning(
            "frontend/dist not found at %s — API-only mode, static file serving disabled",
            FRONTEND_DIST,
        )
        return None

    try:
        assets_dir = resolve_frontend_path(FRONTEND_DIST, "assets")
    except (ValueError, OSError, RuntimeError):
        assets_dir = None
        logger.warning("Skipping frontend assets outside the bundled resource directory")
    if assets_dir is not None and assets_dir.is_dir():
        app.mount(
            "/assets",
            StaticFiles(directory=str(assets_dir)),
            name="static-assets",
        )

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        # Reject unknown /api and /api/* routes with 404, don't fallback to index.html
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API route not found")
        try:
            file_path = resolve_frontend_path(FRONTEND_DIST, full_path)
            if not file_path.is_file():
                # SPA routes may fall back only to an in-directory index file.
                file_path = resolve_frontend_path(FRONTEND_DIST, "index.html")
            if not file_path.is_file():
                raise HTTPException(status_code=404, detail="Frontend resource not found")
        except (ValueError, OSError, RuntimeError):
            raise HTTPException(status_code=404, detail="Frontend resource not found") from None
        return FileResponse(str(file_path))

    return app.router.routes[-1]


_spa_fallback_route = _setup_static_serving()

# Routers the first screen never touches (desktop configuration, backups) are
# imported on the first request that addresses them instead of at startup. Their
# marginal import cost is small (measured ~8 ms of ~580 ms), but it is cost a
# process that never receives such a request does not need to pay, and the tier
# is where a heavier non-first-screen router belongs. The route table stays
# complete for anyone who asks: the middleware in ``app.api.router`` loads a group
# before the request is routed, ``/openapi.json``, ``/docs`` and ``/redoc`` load
# every group first (which is why the schema cache is dropped whenever a group
# lands), and a group is inserted before the SPA fallback so the fallback cannot
# shadow it.
_deferred_routers = install_deferred_routes(app, before=_spa_fallback_route)
_deferred_routers.on_loaded(lambda: setattr(app, "openapi_schema", None))
