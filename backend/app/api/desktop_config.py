"""Desktop configuration API endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from app.models.desktop_config import (
    ConfigStatus,
    ConnectionTestResult,
    DesktopConfig,
    DesktopConfigRequest,
    DesktopConfigResponse,
    LLMProviderConfigRequest,
    ModelFetchResult,
    ProviderInfo,
)
from app.services import desktop_config_service as config_service


router = APIRouter(prefix="/desktop", tags=["desktop"])


def _resolve_request_config(llm: LLMProviderConfigRequest | None) -> DesktopConfig:
    current = config_service.load_config()
    if llm is None:
        return current
    return config_service.save_config(
        DesktopConfigRequest(
            llm=llm,
            backend_port=current.backend_port,
        )
    )


@router.get("/config", response_model=DesktopConfigResponse)
def get_config() -> DesktopConfigResponse:
    return config_service.build_public_config(config_service.load_config())


@router.put("/config", response_model=DesktopConfigResponse)
def update_config(config: DesktopConfigRequest) -> DesktopConfigResponse:
    saved = config_service.save_config(config)
    return config_service.build_public_config(saved)


@router.get("/config/status", response_model=ConfigStatus)
def get_config_status() -> ConfigStatus:
    return config_service.build_config_status(config_service.load_config())


@router.put("/config/llm", response_model=DesktopConfigResponse)
def update_llm_config(
    provider: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    enabled: bool | None = None,
) -> DesktopConfigResponse:
    saved = config_service.update_llm_config(
        provider=provider,
        api_key=api_key,
        base_url=base_url,
        model=model,
        enabled=enabled,
    )
    return config_service.build_public_config(saved)


@router.get("/providers", response_model=list[ProviderInfo])
def list_providers() -> list[ProviderInfo]:
    return config_service.list_providers()


@router.post("/models/fetch", response_model=ModelFetchResult)
async def fetch_models(llm: LLMProviderConfigRequest) -> ModelFetchResult:
    resolved = config_service.resolve_llm_config(config_service.load_config().llm, llm)
    return await config_service.fetch_models(resolved)


@router.post("/config/test-connection", response_model=ConnectionTestResult)
async def test_connection(llm: LLMProviderConfigRequest | None = None) -> ConnectionTestResult:
    current = _resolve_request_config(llm)
    result = await config_service.test_connection(current.llm)
    config_service.save_test_result(current, result)
    return result
