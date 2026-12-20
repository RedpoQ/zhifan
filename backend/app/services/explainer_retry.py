"""One-retry policy for explainer answers: safe degradations, retry once (#1067)."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

SAFE_DEGRADE_PREFIXES = ("svg:", "scene:", "mechanism:", "param:")
MISSING_TEXT_ALTERNATIVE = "fallback:text_alternative_missing"


def missing_text_alternative_reason(data: Mapping[str, Any]) -> str | None:
    """Return a retry reason only for healthy visuals missing their text alternative.

    Safe rejections/degradations (`svg:rejected`, `scene:<code>`, malformed demo)
    are never retried: they already returned a readable text fallback and the
    user should not pay for a second model call.
    """
    if data.get("demoFallbackReason"):
        return None
    visual = data.get("svg") or data.get("generic") is not None
    visual = visual or data.get("demo") is not None
    if data.get("fallbackComplete") is False and visual:
        diagnostic = data.get("fallbackDiagnostic")
        if isinstance(diagnostic, str) and diagnostic.strip():
            return diagnostic.strip()
        return MISSING_TEXT_ALTERNATIVE
    return None


def retry_exception_reason(exc: BaseException, *, refused: bool) -> str | None:
    """Only a provider refusal or an invalid-model-response protocol error retries."""
    if refused:
        return "retry:provider"
    code = getattr(exc, "code", None)
    if code != "INVALID_MODEL_RESPONSE":
        return None
    return f"retry:{str(code).lower()}"


def record_text_retry(data: dict[str, Any], diagnostic: str) -> dict[str, Any]:
    data["fallbackRetryReason"] = diagnostic
    return mark_retry_result(data, f"retry:{diagnostic}")


def mark_retry_result(data: dict[str, Any], reason: str) -> dict[str, Any]:
    """Record why a retry degraded, without overwriting an existing fallback reason."""
    shape = data.get("demoShape")
    degraded = not (data.get("generic") or data.get("svg"))
    degraded = degraded and shape != "mechanism"
    if degraded and not data.get("demoFallbackReason"):
        data["demoFallbackReason"] = reason
    return data


__all__ = [
    "MISSING_TEXT_ALTERNATIVE",
    "SAFE_DEGRADE_PREFIXES",
    "mark_retry_result",
    "missing_text_alternative_reason",
    "record_text_retry",
    "retry_exception_reason",
]
