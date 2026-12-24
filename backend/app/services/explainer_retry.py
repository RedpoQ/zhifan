"""One-retry policy for explainer answers: safe degradations, retry once (#1067)."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.services import explainer_model_call
from app.services.explainer_fallback import has_visual_payload
from app.services.llm_client import LLMTruncatedError

RETRY_PREFIX = "retry:"
MISSING_TEXT_ALTERNATIVE = "text_alternative:missing"


def missing_text_alternative_reason(data: Mapping[str, Any]) -> str | None:
    """Return a retry reason only for healthy visuals missing their text alternative.

    Safe rejections/degradations (`svg:rejected`, `scene:<code>`, malformed demo)
    are never retried. Incomplete concept coverage with a present alternative is
    diagnostic only, not a missing-text retry.
    """
    if data.get("demoFallbackReason") or data.get("textAlternative"):
        return None
    visual = has_visual_payload(data)
    if data.get("fallbackComplete") is False and visual:
        diagnostic = data.get("fallbackDiagnostic")
        if isinstance(diagnostic, str) and diagnostic.startswith("text_alternative:"):
            return diagnostic.strip()
        return MISSING_TEXT_ALTERNATIVE
    return None


def exception_retry_message(
    exc: BaseException, client: Any, *, refused: bool
) -> str:
    return (
        f"explainer answer failed ({getattr(exc, 'cause', exc)!r}"
        f"{explainer_model_call.reply_note(client)}); retrying ("
        f"{'steps-only prompt' if refused else 'shorter answer, same contract'})"
    )


def retry_exception_reason(exc: BaseException, *, refused: bool) -> str | None:
    """Only a provider refusal or an invalid-model-response protocol error retries."""
    if isinstance(exc, explainer_model_call.ProviderFailure) and isinstance(
        exc.cause, LLMTruncatedError
    ):
        return "invalid_model_response"
    if refused:
        return "provider"
    code = getattr(exc, "code", None)
    if code != "INVALID_MODEL_RESPONSE":
        return None
    return str(code).lower()


def mark_retry_result(data: dict[str, Any], reason: str) -> dict[str, Any]:
    """Persist the bare retry reason and mark only a non-visual result as degraded."""
    data["fallbackRetryReason"] = reason
    if not has_visual_payload(data) and not data.get("demoFallbackReason"):
        data["demoFallbackReason"] = f"{RETRY_PREFIX}{reason}"
    if data.get("demoFallbackReason"):
        data["degraded"] = True
        data["reason"] = data["demoFallbackReason"]
    else:
        data.setdefault("degraded", False)
    return data


__all__ = [
    "MISSING_TEXT_ALTERNATIVE",
    "RETRY_PREFIX",
    "exception_retry_message",
    "mark_retry_result",
    "missing_text_alternative_reason",
    "retry_exception_reason",
]
