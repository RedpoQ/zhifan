"""Which fixed request headers a provider endpoint requires - decided once.

#512: the ``opencode.ai`` gateway refuses a request that carries no
``x-opencode-session`` header (HTTP 400 ``MissingSessionID``). The DSH run path
sent it, so Agent runs worked, while every direct HTTP caller (``llm_client``,
the provider probe) sent only ``Authorization`` and was refused. Two behaviours,
one rule - so the rule lives here and every caller asks this module instead of
carrying its own copy.

Rules this module keeps:

* **one judgement.** :func:`session_header_for` is the only place that answers
  "does this endpoint need a session header, and which one". The ``opencode.ai``
  family - the apex **and** every subdomain - does; nothing else does. The apex
  is listed explicitly because the provider row uses it
  (``https://opencode.ai/inference/go/openai/v1``): a suffix-only rule misses it,
  which is exactly how the direct path stayed broken.
* **one value rule.** :func:`session_id_for` is the only place that answers "which
  value goes on the wire": the caller's conversation id wins **when this endpoint
  requires the session header and the caller is in a conversation**, otherwise the
  caller's own fallback applies. Both paths that send the header use it -- a direct
  HTTP call (:func:`request_headers`, falling back to the process-wide id) and the
  DSH run path (:func:`app.services.agent.dsh_launch._session_id`, falling back to
  that run's own id) -- so the two can never drift apart. "Which endpoints require
  the header, and its name" is :func:`session_header_for`; nothing here decides
  that again.
* **one value per process.** :func:`default_session_id` is minted once and
  reused as the direct path's fallback. The gateway bills and rate-limits per
  session, so a fresh id per request would be a fresh quota per request. A caller
  that holds a conversation passes that id in; it must stay stable for the whole
  conversation, never per request.
* **merge, never overwrite.** :func:`request_headers` takes the caller's own
  headers and only adds what is missing, so a declaration that already carries a
  header keeps it.
* **no secret handling.** The API key is formatted into an ``Authorization``
  value the caller already holds; nothing here reads, stores or logs a
  credential.

What this module deliberately does *not* own: the DSH patch text
(:func:`app.services.agent.run_credential_delivery.dsh_provider_patch`) and which
SDK session id the runtime derives. They call in for the judgement, not for the
wire format.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Mapping
from urllib.parse import urlsplit

#: The header the OpenCode gateway reads.
OPENCODE_SESSION_HEADER = "x-opencode-session"

#: Host family -> the session header it requires. A host matches when it equals
#: the domain or ends with ``"." + domain``.
SESSION_HEADERS_BY_HOST: Mapping[str, str] = {
    "opencode.ai": OPENCODE_SESSION_HEADER,
}

#: Prefix of the fallback id. Recognisable in a gateway's logs as ours, and
#: distinct from a conversation id, so the two can be told apart when debugging.
DEFAULT_SESSION_PREFIX = "zhifan-"

_lock = threading.Lock()
_default_session_id: str | None = None


def default_session_id() -> str:
    """The process-wide session id for callers with no conversation context.

    Stable for the life of the process (see the module docstring: the gateway
    bills and limits per session). Thread-safe: two first callers get one value.
    """

    global _default_session_id
    with _lock:
        if _default_session_id is None:
            _default_session_id = f"{DEFAULT_SESSION_PREFIX}{uuid.uuid4().hex}"
        return _default_session_id


def session_header_for(base_url: str) -> str | None:
    """The session header this endpoint requires, or ``None`` if it needs none."""

    try:
        host = (urlsplit(base_url).hostname or "").strip().lower()
    except ValueError:  # a malformed URL is the caller's error, not a header
        return None
    if not host:
        return None
    for domain, header in SESSION_HEADERS_BY_HOST.items():
        if host == domain or host.endswith(f".{domain}"):
            return header
    return None


def _has_header(headers: Mapping[str, str], name: str) -> bool:
    """HTTP header names are case-insensitive, so a caller's ``X-Foo`` counts."""

    wanted = name.lower()
    return any(existing.lower() == wanted for existing in headers)


def session_id_for(
    base_url: str,
    conversation_id: str | None,
    *,
    fallback: str | None = None,
) -> str:
    """The session value one request to ``base_url`` carries -- decided once.

    The rule both senders follow: the conversation wins only when this endpoint
    requires a session header **and** the caller is in a conversation; otherwise
    the caller's own fallback applies. The fallbacks differ by path and that is
    all that differs: a direct HTTP call has no run to name, so it falls back to
    :func:`default_session_id` (the process-wide id), while the DSH run path
    passes ``zhifan-{run_id}`` for the run it started.

    ``fallback`` omitted means :func:`default_session_id`. An empty or blank
    ``conversation_id`` counts as no conversation, so a caller may hand over the
    raw column value.
    """

    conversation = (conversation_id or "").strip()
    if conversation and session_header_for(base_url) is not None:
        return conversation
    return fallback or default_session_id()


def request_headers(
    base_url: str,
    *,
    session_id: str | None = None,
    api_key: str | None = None,
    headers: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """The headers one request to ``base_url`` must carry.

    ``session_id`` is the conversation the caller is in when it holds one; the
    value rule (conversation wins only where the endpoint requires the header) is
    :func:`session_id_for`, and without a conversation it is the process-wide id.
    ``headers`` are the caller's own headers, kept as given. ``api_key`` becomes a
    bearer ``Authorization`` only when the caller did not already supply one.
    """

    merged = dict(headers or {})
    if api_key is not None and not _has_header(merged, "Authorization"):
        merged["Authorization"] = f"Bearer {api_key}"
    name = session_header_for(base_url)
    if name is not None and not _has_header(merged, name):
        merged[name] = session_id_for(base_url, session_id)
    return merged


__all__ = [
    "DEFAULT_SESSION_PREFIX",
    "OPENCODE_SESSION_HEADER",
    "SESSION_HEADERS_BY_HOST",
    "default_session_id",
    "request_headers",
    "session_header_for",
    "session_id_for",
]
