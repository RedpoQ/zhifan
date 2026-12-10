"""Desktop configuration API: a compatibility surface, not a second store.

The `llm` section of ``~/.zhifan/config.json`` is a **migration source** since the
provider-config unification (ADR §2.1, approved as A2 phase 1). That changes the
meaning of every endpoint here, and the changes are deliberate:

* **reads project.** ``GET /config`` and ``GET /config/status`` answer their
  ``llm`` part from the unified provider configuration (active provider + its
  readable credential), never from the retired file. Reporting the file would
  let this endpoint say "configured" about a provider the Agent will not use.
* **writes that touch ``llm`` are refused.** ``409`` with
  ``detail.code = "llm_config_moved"`` and a pointer at ``/api/agent/providers``.
  Silently dropping the request, or quietly writing the old store again, would
  both keep the second source alive without telling anyone.
* **a write that does not touch ``llm`` keeps working.** ``backend_port`` is still
  a desktop setting; it is saved without rewriting the ``llm`` object.
* **the probes never persist and follow the unified target.** ``test-connection``
  and ``models/fetch`` make a real outbound request against the active provider
  and return the result. Storing it as ``llm.last_test_success`` was the old
  chain's job; the provider model has no such column (a probe is stateless), and
  writing it here would be a request path writing the retired section. ``applied``
  is therefore always ``false``. With no provider selected they answer "no
  provider configured" instead of reading the retired ``llm`` section.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.models.desktop_config import (
    ConfigStatus,
    ConnectionTestResult,
    DesktopConfigRequest,
    DesktopConfigResponse,
    LLMProviderConfig,
    LLMProviderConfigRequest,
    MaskedLLMProviderConfig,
    ModelFetchResult,
    ProviderInfo,
)
from app.services import desktop_config_service as config_service
from app.services import desktop_llm_projection
from app.services.agent.provider_service import CREDENTIAL_MASK

router = APIRouter(prefix="/desktop", tags=["desktop"])

#: Stable code for "this configuration no longer lives here". The UI can branch
#: on it and offer the new route instead of surfacing a bare 409.
LLM_CONFIG_MOVED = "llm_config_moved"
LLM_CONFIG_MOVED_TO = "/api/agent/providers"
#: A configuration file that exists but cannot be parsed is never rewritten.
DESKTOP_CONFIG_UNREADABLE = "desktop_config_unreadable"
#: The probes answer "no provider" instead of falling back to the retired file.
PROVIDER_REQUIRED_MESSAGE = (
    "尚未配置 Provider：请先在 /api/agent/providers 选择当前提供商"
)
#: ``LLMProviderConfig`` keeps the legacy two-value enum (frontend types and the
#: echoed ``provider`` field), so a projected provider id outside it is echoed as
#: the default. The endpoint/base URL/key/model are always the provider's own.
_LEGACY_PROVIDER_IDS = ("deepseek", "mimo")


def _llm_config_moved() -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "code": LLM_CONFIG_MOVED,
            "message": (
                "the desktop llm configuration moved; provider configuration is "
                "owned by /api/agent/providers and this section is only a migration "
                "source"
            ),
            "movedTo": LLM_CONFIG_MOVED_TO,
        },
    )


def _projected_probe_base() -> LLMProviderConfig | None:
    """The probe's default target: the unified configuration, never the old file."""

    target = desktop_llm_projection.probe_target()
    if target is None:
        return None
    return LLMProviderConfig(
        provider=target.provider_id if target.provider_id in _LEGACY_PROVIDER_IDS else "deepseek",
        api_key=target.api_key,
        base_url=target.base_url,
        model=target.model,
        enabled=True,
    )


def _projected_llm(view: "desktop_llm_projection.UnifiedLlmView") -> MaskedLLMProviderConfig:
    return MaskedLLMProviderConfig(
        provider=view.provider_id or "deepseek",
        base_url=view.base_url,
        model=view.model,
        enabled=view.provider_id is not None,
        has_api_key=view.credential_configured,
        masked_api_key=CREDENTIAL_MASK if view.credential_configured else None,
        # No equivalent column: a provider probe is stateless, so the honest
        # answer is "not recorded here" instead of a stale value from the file.
        last_test_success=None,
        last_test_message=None,
    )


@router.get("/config", response_model=DesktopConfigResponse)
def get_config() -> DesktopConfigResponse:
    current = config_service.load_config()
    return DesktopConfigResponse(
        llm=_projected_llm(desktop_llm_projection.current_llm()),
        backend_port=current.backend_port,
    )


@router.put("/config", response_model=DesktopConfigResponse)
def update_config(config: DesktopConfigRequest) -> DesktopConfigResponse:
    if "llm" in config.model_fields_set:
        raise _llm_config_moved()
    try:
        saved = config_service.save_backend_port(config.backend_port)
    except config_service.DesktopConfigUnreadable as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": DESKTOP_CONFIG_UNREADABLE,
                "message": (
                    "the desktop configuration file cannot be read or parsed; it "
                    "was left untouched instead of being replaced"
                ),
            },
        ) from exc
    return DesktopConfigResponse(
        llm=_projected_llm(desktop_llm_projection.current_llm()),
        backend_port=saved.backend_port,
    )


@router.get("/config/status", response_model=ConfigStatus)
def get_config_status() -> ConfigStatus:
    view = desktop_llm_projection.current_llm()
    return ConfigStatus(
        configured=view.configured,
        provider=view.provider_id,
        has_api_key=view.credential_configured,
        base_url=view.base_url if view.provider_id is not None else None,
        model=view.model if view.provider_id is not None else None,
        llm_enabled=view.provider_id is not None,
        # "connected"/"failed" came from a persisted probe result, which the
        # unified model does not keep; configured reflects authentication readiness.
        state="configured" if view.configured else "unconfigured",
        last_test_message=None,
    )


@router.put("/config/llm", response_model=DesktopConfigResponse)
def update_llm_config(
    provider: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    enabled: bool | None = None,
) -> DesktopConfigResponse:
    """Retired write path: every call is refused, never dropped."""

    raise _llm_config_moved()


@router.get("/providers", response_model=list[ProviderInfo])
def list_providers() -> list[ProviderInfo]:
    return config_service.list_providers()


@router.post("/models/fetch", response_model=ModelFetchResult)
async def fetch_models(llm: LLMProviderConfigRequest) -> ModelFetchResult:
    """List the models the *unified* target serves (a real request; no storage).

    The default target is the active provider. With none, the answer is an explicit
    "no provider configured": falling back to ``config.json`` would probe an
    endpoint (and key) the Agent no longer uses.
    """

    base = _projected_probe_base()
    if base is None:
        return ModelFetchResult(
            provider="deepseek",
            models=[],
            source="builtin",
            success=False,
            message=PROVIDER_REQUIRED_MESSAGE,
        )
    return await config_service.fetch_models(config_service.resolve_llm_config(base, llm))


@router.post("/config/test-connection", response_model=ConnectionTestResult)
async def test_connection(
    llm: LLMProviderConfigRequest | None = None,
) -> ConnectionTestResult:
    """Probe a target's ``/models`` endpoint; the result is not stored.

    A body is still accepted so an ad-hoc probe keeps working during the
    transition; the new equivalent with persisted state is
    ``POST /api/agent/providers/{id}/test``.
    """

    base = _projected_probe_base()
    if base is None:
        return ConnectionTestResult(
            success=False,
            message=PROVIDER_REQUIRED_MESSAGE,
            provider=None,
            model=None,
        )
    resolved = base if llm is None else config_service.resolve_llm_config(base, llm)
    result = await config_service.test_connection(resolved)
    result.applied = False
    return result
