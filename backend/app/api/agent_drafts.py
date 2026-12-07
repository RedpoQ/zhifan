"""Provider request → draft mapping for the Agent API.

Extracted from ``app.api.agent`` so that module stays under its file-size
ceiling (G11). Pure translation: no store, no service call, no error mapping.

``request`` is annotated ``Any`` on purpose. Its real type is ``ProviderRequest``,
a wire model owned by ``app.api.agent``; importing it here would make this module
depend back on the one it was split out of, and the architecture gate (G7) treats
that direction as the wrong shape. The caller passes a ``ProviderRequest``.
"""

from __future__ import annotations

from typing import Any

from app.services.agent.provider_service import ProviderDraft, ProviderModel


def to_provider_draft(provider_id: str, request: Any) -> ProviderDraft:
    return ProviderDraft(
        id=provider_id,
        name=request.name,
        kind=request.kind,
        protocol=request.protocol,
        base_url=request.baseUrl,
        models=tuple(
            ProviderModel(id=model.id, name=model.name or model.id, max_tokens=model.maxTokens)
            for model in request.models
        ),
        current_model_id=request.currentModelId,
        auth_mode=request.authMode,
        credential=request.apiKey,
        clear_credential=request.clearCredential,
    )
