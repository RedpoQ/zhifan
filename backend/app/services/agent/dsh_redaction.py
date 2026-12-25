"""Redaction of credential values in anything a human or a row will see.

Truncation is not redaction: a runtime or provider may echo a key in a stderr
tail, an error body or a JSON-RPC message, and that string must never reach a run
row, an event, an HTTP response or a log line. Every module that builds such a
string (transport diagnostics, launch failures, a run's terminal outcome) uses
this one implementation, so no path is left unprotected by accident.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

#: An env var whose *name* looks like a credential is redacted from diagnostics
#: even outside the per-run preparation (trial/config injections).
CREDENTIAL_ENV_NAME = re.compile(
    r"(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|AUTH)", re.IGNORECASE
)
REDACTION_PLACEHOLDER = "***"


def redact_text(text: str, redactions: Sequence[str]) -> str:
    """Replace every known credential value in ``text`` with ``***``.

    Longer values are replaced first so a value that contains another one is not
    half-redacted.
    """

    result = text
    for value in sorted({v for v in redactions if v}, key=len, reverse=True):
        result = result.replace(value, REDACTION_PLACEHOLDER)
    return result


def redact_exception(exc: BaseException, redactions: Sequence[str]) -> str:
    """A ``type: message`` line with every credential value removed."""

    return redact_text(f"{type(exc).__name__}: {exc}", redactions)


def credential_env_values(env: Mapping[str, str]) -> tuple[str, ...]:
    """Values in ``env`` whose variable *name* looks like a credential."""

    return tuple(
        value
        for name, value in env.items()
        if value and CREDENTIAL_ENV_NAME.search(name)
    )


__all__ = [
    "CREDENTIAL_ENV_NAME",
    "REDACTION_PLACEHOLDER",
    "credential_env_values",
    "redact_exception",
    "redact_text",
]
