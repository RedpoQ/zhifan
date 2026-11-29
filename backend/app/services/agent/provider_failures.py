"""Provider failure classification: one owner for "why did the call fail".

Both the settings probe (``provider_service``) and the DSH runtime need the same
answer to that question, and they must not answer it differently: a probe that
calls the same answer ``AUTH_INVALID`` while a run calls it
``MODEL_NOT_ENTITLED`` tells a user to re-enter a key that is actually fine
(ARCHITECTURE_CONTRACT §5). The exception kinds and their domain codes are
Provider semantics, so they live here rather than in the runtime that happens to
report them first.

The HTTP-status *text* extraction lives here too, because the status is part of
the classification input; DSH's own ``turn/end`` decoding stays on the protocol
side (``dsh_events``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.services.agent.runtime_adapter import PROVIDER_ERROR_TO_DOMAIN, ProviderErrorKind

# Matches the leading HTTP status some adapters put in front of the body, e.g.
# llm-pi-ai's `"401: {\"message\": \"…\"}"`. Deliberately anchored: a bare
# three-digit match anywhere would also hit stack-trace line numbers.
_LEADING_HTTP_STATUS = re.compile(r"^\s*([1-5]\d{2})\s*[:\-\u2013]")
# Labelled form, e.g. "HTTP 502" or "statusCode: 429". The label is required: a
# bare number anywhere in a message is usually a line number, not a status.
_LABELLED_HTTP_STATUS = re.compile(
    r"\b(?:HTTP|status(?:Code)?)\b\W{0,4}([1-5]\d{2})\b", re.IGNORECASE
)

# Message shapes that identify a local configuration problem rather than an
# outage. Kept as patterns, not equality checks, because the wording belongs to
# the adapter and changes between releases.
_MISSING_CREDENTIAL_HINTS = (
    "no api key",
    "missing credential",
    "missing_credential",
    "api key is not set",
    "no credential",
)
_AUTH_HINTS = ("unauthorized", "invalid api key", "invalid_api_key", "authentication")
_MODEL_HINTS = (
    "no configured model",
    "unsupported model",
    "unknown model",
    "no adapter registered",
    "model not found",
    "model is not configured",
)


@dataclass(frozen=True, slots=True)
class ProviderFailure:
    """A classified provider failure, ready to become a terminal run outcome."""

    kind: ProviderErrorKind
    domain_code: str
    provider_code: str | None
    http_status: int | None
    message: str | None

    def outcome_kwargs(self) -> dict[str, object]:
        return {
            "error_code": self.domain_code,
            "error_message": self.message,
            "provider_code": self.provider_code,
            "http_status": self.http_status,
        }


def extract_http_status(*values: object) -> int | None:
    """First HTTP status found in a structured field or a message prefix."""

    for value in values:
        if isinstance(value, dict):
            for key in ("status", "statusCode", "httpStatus", "status_code"):
                candidate = value.get(key)
                if isinstance(candidate, int) and not isinstance(candidate, bool):
                    if 100 <= candidate <= 599:
                        return candidate
            found = extract_http_status(*value.values())
            if found is not None:
                return found
        elif isinstance(value, list):
            found = extract_http_status(*value)
            if found is not None:
                return found
        elif isinstance(value, str):
            # Only a bounded prefix is inspected: an error message can be huge,
            # and the status this adapter reports sits at the start of it.
            head = value[:200]
            match = _LEADING_HTTP_STATUS.match(head) or _LABELLED_HTTP_STATUS.search(head)
            if match:
                return int(match.group(1))
    return None


def classify_provider_error(
    *,
    provider_code: str | None = None,
    message: str | None = None,
    http_status: int | None = None,
    model_id: str | None = None,
) -> ProviderFailure:
    """Map an adapter's error report onto the provider failure kinds.

    Order matters: an explicit status code beats an adapter code, which beats
    message hints. ``MISSING_CREDENTIAL`` is checked before the generic auth hint
    so "no API key" is not reported as a rejected key.

    ``model_id`` is what the caller asked for. A 403/404 that names that model is
    not "the credential was refused" - the key was accepted and this model is not
    available to it - so it gets its own kind. Without the model id in the
    message the distinction cannot be made and the status decides.
    """

    lowered = (message or "").lower()
    code_upper = (provider_code or "").upper()
    status = http_status
    model = (model_id or "").strip().lower()
    names_model = bool(model) and model in lowered

    if code_upper == "MISSING_CREDENTIAL" or any(
        hint in lowered for hint in _MISSING_CREDENTIAL_HINTS
    ):
        kind = ProviderErrorKind.MISSING_CREDENTIAL
    elif status in (403, 404) and names_model:
        kind = ProviderErrorKind.MODEL_NOT_ENTITLED
    elif status in (401, 403) or code_upper in {"AUTH", "AUTH_INVALID", "UNAUTHORIZED"}:
        kind = ProviderErrorKind.AUTH_INVALID
        # An auth failure without a status is still an auth failure: 401 is the
        # only status the gateway documents for it.
        status = status or 401
    elif code_upper in {"MODEL_NOT_CONFIGURED", "MODEL_UNKNOWN"} or any(
        hint in lowered for hint in _MODEL_HINTS
    ):
        kind = ProviderErrorKind.MODEL_NOT_CONFIGURED
    elif any(hint in lowered for hint in _AUTH_HINTS):
        kind = ProviderErrorKind.AUTH_INVALID
        status = status or 401
    else:
        # 5xx, timeouts and rate limits are all "the provider did not answer",
        # and an unclassified failure is not a reason to tell the user anything
        # more specific than that.
        kind = ProviderErrorKind.PROVIDER_UNAVAILABLE

    return ProviderFailure(
        kind=kind,
        domain_code=PROVIDER_ERROR_TO_DOMAIN[kind],
        provider_code=provider_code,
        http_status=status,
        message=message,
    )


__all__ = [
    "ProviderFailure",
    "classify_provider_error",
    "extract_http_status",
]
