"""Desktop configuration models for the Tauri client."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


ProviderId = Literal["deepseek", "mimo"]
ConfigState = Literal["unconfigured", "configured", "connected", "failed"]
ModelSource = Literal["remote", "builtin"]


class LLMProviderConfig(BaseModel):
    """LLM provider configuration stored on the local machine."""

    provider: ProviderId = Field(default="deepseek")
    api_key: str = Field(default="", description="Local-only API key")
    base_url: str = Field(default="", description="OpenAI-compatible base URL")
    model: str = Field(default="", description="Selected model name")
    enabled: bool = Field(default=False)
    last_test_success: bool | None = Field(default=None)
    last_test_message: str | None = Field(default=None)


class LLMProviderConfigRequest(LLMProviderConfig):
    """Omitted/blank key retains only at the same target; null clears; nonblank replaces."""

    api_key: str | None = Field(default=None, description="Omit/blank to retain at same target; null to clear")


class DesktopConfigRequest(BaseModel):
    """Desktop configuration request body accepted from the UI."""

    llm: LLMProviderConfigRequest = Field(default_factory=LLMProviderConfigRequest)
    backend_port: int = Field(default=8010)


class DesktopConfig(BaseModel):
    """Full desktop configuration file contents."""

    llm: LLMProviderConfig = Field(default_factory=LLMProviderConfig)
    backend_port: int = Field(default=8010)


class MaskedLLMProviderConfig(BaseModel):
    """Safe desktop LLM configuration returned to the UI.

    ``provider`` is a plain string because this view is now a *projection* of the
    Agent provider configuration: provider ids are user-chosen (``magpie``,
    ``deepseek``...), not the two-value legacy enum. The catalog endpoints keep
    ``ProviderId``; only the projected read surface widens.
    """

    provider: str = Field(default="deepseek")
    base_url: str = Field(default="", description="OpenAI-compatible base URL")
    model: str = Field(default="", description="Selected model name")
    enabled: bool = Field(default=False)
    has_api_key: bool = Field(default=False)
    masked_api_key: str | None = Field(default=None)
    last_test_success: bool | None = Field(default=None)
    last_test_message: str | None = Field(default=None)


class DesktopConfigResponse(BaseModel):
    """Safe desktop configuration response without secrets."""

    llm: MaskedLLMProviderConfig
    backend_port: int = Field(default=8010)


class ConfigStatus(BaseModel):
    """Safe configuration status for launcher and settings UI."""

    configured: bool
    provider: str | None = None
    has_api_key: bool = False
    base_url: str | None = None
    model: str | None = None
    llm_enabled: bool = False
    state: ConfigState = "unconfigured"
    last_test_message: str | None = None


class ConnectionTestResult(BaseModel):
    """Connection test result returned by the backend."""

    success: bool
    applied: bool = Field(default=False, description="Completion was applied to the current configuration")
    message: str
    provider: ProviderId | None = None
    model: str | None = None


class ProviderInfo(BaseModel):
    """Built-in provider metadata exposed to the desktop UI."""

    id: ProviderId
    name: str
    default_base_url: str
    default_model: str
    models: list[str]
    models_source: Literal["builtin"] = "builtin"
    api_format: Literal["openai-compatible"] = "openai-compatible"
    auth_header: Literal["Authorization: Bearer"] = "Authorization: Bearer"
    supports_remote_models: bool = True


class ModelFetchResult(BaseModel):
    """Remote-or-builtin model list response."""

    provider: ProviderId
    models: list[str]
    source: ModelSource
    success: bool
    message: str
