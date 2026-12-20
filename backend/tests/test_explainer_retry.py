"""One-retry policy for explainer degradations (#1067)."""
from __future__ import annotations

import pytest

from app.services import explainer_retry


def test_only_provider_or_protocol_errors_get_one_retry() -> None:
    class ProtocolError(BaseException):
        code = "INVALID_MODEL_RESPONSE"

    class InputError(BaseException):
        code = "INVALID_EXPLAINER_INPUT"

    assert explainer_retry.retry_exception_reason(ProtocolError(), refused=False) == (
        "invalid_model_response"
    )
    assert explainer_retry.retry_exception_reason(InputError(), refused=False) is None
    assert explainer_retry.retry_exception_reason(ProtocolError(), refused=True) == (
        "provider"
    )


def test_missing_text_alternative_retries_only_healthy_visuals() -> None:
    missing = {
        "svg": "<svg></svg>",
        "fallbackComplete": False,
        "fallbackDiagnostic": "text_alternative:missing",
    }
    assert explainer_retry.missing_text_alternative_reason(missing) == (
        "text_alternative:missing"
    )
    assert explainer_retry.missing_text_alternative_reason(
        {**missing, "fallbackComplete": True}
    ) is None
    assert explainer_retry.missing_text_alternative_reason(
        {**missing, "demoFallbackReason": "svg:rejected"}
    ) is None
    assert explainer_retry.missing_text_alternative_reason(
        {**missing, "demoFallbackReason": "scene:process:entities"}
    ) is None
    assert explainer_retry.missing_text_alternative_reason(
        {"steps": [{"text": "纯文字"}], "fallbackComplete": True}
    ) is None


def test_retry_reason_is_recorded_without_overwriting_a_safe_degradation() -> None:
    degraded = explainer_retry.mark_retry_result(
        {"demoShape": "steps", "steps": [{"text": "要点"}]},
        "text_alternative:missing",
    )
    assert degraded["fallbackRetryReason"] == "text_alternative:missing"
    assert degraded["demoFallbackReason"] == "retry:text_alternative:missing"

    healthy = explainer_retry.mark_retry_result(
        {"demoShape": "svg", "svg": "<svg/>", "demoFallbackReason": "svg:rejected"},
        "text_alternative:missing",
    )
    assert healthy["demoFallbackReason"] == "svg:rejected"

    param = explainer_retry.mark_retry_result(
        {"demoShape": "param", "demo": {"shape": "param", "family": "quadratic"}},
        "invalid_model_response",
    )
    assert param["fallbackRetryReason"] == "invalid_model_response"
    assert "demoFallbackReason" not in param
