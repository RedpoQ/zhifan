from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.models.schemas import HealthResponse
from app.storage.database import get_default_database_path, init_database

APP_SERVICE_NAME = "zhifan-backend"
APP_VERSION = "0.1-alpha"

app = FastAPI(
    title="zhifan-backend",
    version=APP_VERSION,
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
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)


@app.on_event("startup")
def _startup_init_database() -> None:
    init_database(get_default_database_path())


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        service=APP_SERVICE_NAME,
        version=APP_VERSION,
    )
