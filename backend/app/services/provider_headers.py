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
* **one marker for "no key" on the run path.** A provider with no credential is a
  supported configuration (a local gateway). :func:`keyless_auth_headers` is the
  only place that answers "what does the DSH run's request carry": a fixed,
  non-secret value on the one header the runtime's own request-auth assertion
  requires. The settings probe asks it too, so "test connection" cannot be green
  while a run is refused with 401 (#695). It is *not* a credential and must never
  be folded into a bearer value.
  The direct model clients are deliberately **not** included: they send
  ``Bearer <placeholder>`` (``model_access`` + ``llm_client``), they were working
  before this issue, and moving a working caller onto the run's marker would
  regress a gateway that tolerates the bearer shape but refuses a bare marker.
  ``tests/test_provider_auth_delivery.py`` pins that value instead.
* **no secret handling.** The API key is formatted into an ``Authorization``
  value the caller already holds; nothing here reads, stores or logs a
  credential. A keyless caller passes ``keyless=True``, which never emits a
  ``Bearer`` value.
* **name this app, and its conversation.** Two headers go on every request we
  send: ``User-Agent: zhifan/<version>`` (:func:`app_user_agent`) and, when the
  caller is in a conversation, ``X-Magpie-Session`` (:func:`gateway_session_for`).
  Neither is *required* by a vendor, which is why they are not in
  :func:`session_header_for`: a gateway reads them and a vendor ignores them, so
  one rule covers a local gateway, a shared one and a vendor alike. Without them
  a gateway counts this app as the HTTP library that carried the request
  (``python-httpx``) and cannot tell one of its conversations from another.
  A gateway that names apps by the key they send (magpie: ``Authorization: Bearer
  magpie-<app-id>``) names this app by the key the caller configured, so nothing
  here has to recognise which gateway it is talking to.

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

from app.version import get_version

#: The header the OpenCode gateway reads.
OPENCODE_SESSION_HEADER = "x-opencode-session"

#: The header the magpie gateway reads as the conversation a call belongs to
#: (``X-Magpie-Session``). Its value is opaque to a vendor and names no content.
MAGPIE_SESSION_HEADER = "X-Magpie-Session"

#: The header that names the app behind a request.
USER_AGENT_HEADER = "User-Agent"

#: The name this app answers to in a gateway's usage and context report.
APP_ID = "zhifan"

KEYLESS_AUTH_PLACEHOLDER = "none"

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
_app_user_agent: str | None = None


def _app_version() -> str:
    """The shipped version, or ``"unknown"`` for a build without a manifest.

    A missing or unreadable ``VERSION.json`` must not cost the app its name: the
    request still goes out, and it still says ``zhifan``.
    """

    try:
        return get_version()["version"]
    except (RuntimeError, OSError, ValueError):
        return "unknown"


def app_user_agent() -> str:
    """``zhifan/<version>`` - what every request from this app says it is.

    Minted once per process: the version cannot change under a running build, and
    a header builder should not read a file per request. A gateway that counts a
    call by the first word of its User-Agent then names this app instead of the
    HTTP library that sent it.
    """

    global _app_user_agent
    with _lock:
        if _app_user_agent is None:
            _app_user_agent = f"{APP_ID}/{_app_version()}"
        return _app_user_agent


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


def keyless_auth_headers() -> dict[str, str]:
    """The fixed header a request with no credential carries - decided once.

    Lower-case name: that is the spelling the ``llm-pi-ai`` patch declares, and
    the run path is the sender whose wire format cannot change.
    """

    return {"authorization": KEYLESS_AUTH_PLACEHOLDER}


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


def gateway_session_for(
    conversation_id: str | None, *, fallback: str | None = None
) -> str | None:
    """The conversation a gateway is told this request belongs to, or ``None``.

    The value is the caller's conversation -- the same id the endpoint-specific
    headers carry -- or the caller's own fallback (a run's id) when it is in none.

    There is deliberately **no process-wide default**, unlike
    :func:`session_id_for`: that id exists to give an endpoint which bills per
    session one stable value, while this header names a *conversation*. One id for
    every unrelated call would report them all as a single conversation, which is
    the opposite of what it is for. A call with no conversation sends nothing and
    the gateway derives its own id from the prompt.
    """

    conversation = (conversation_id or "").strip()
    if conversation:
        return conversation
    return (fallback or "").strip() or None


def request_headers(
    base_url: str,
    *,
    session_id: str | None = None,
    session_fallback: str | None = None,
    api_key: str | None = None,
    headers: Mapping[str, str] | None = None,
    user_agent: bool = True,
    keyless: bool = False,
) -> dict[str, str]:
    """The headers one request to ``base_url`` must carry.

    ``session_id`` is the conversation the caller is in when it holds one; the
    value rule (conversation wins only where the endpoint requires the header) is
    :func:`session_id_for`, and without a conversation it is the process-wide id.
    ``session_fallback`` is the caller's own id for a request that belongs to no
    conversation (a run naming itself), and is what :func:`gateway_session_for`
    falls back to. ``headers`` are the caller's own headers, kept as given.
    ``api_key`` becomes a bearer ``Authorization`` only when the caller did not
    already supply one. ``user_agent`` is ``False`` for a sender whose runtime
    replaces it (see :func:`app.services.agent.run_credential_delivery.dsh_provider_patch`).
    ``keyless`` says this provider has no credential: the request carries
    :func:`keyless_auth_headers` instead of a bearer, and an ``api_key`` is
    ignored rather than sent (#695 - a caller's mistake must not become a
    credential on the wire). It is what the settings probe passes, because the
    probe has to send what the run sends; the direct model clients keep their own
    ``Bearer`` value (see the module rules above).
    """

    merged = dict(headers or {})
    if user_agent and not _has_header(merged, USER_AGENT_HEADER):
        merged[USER_AGENT_HEADER] = app_user_agent()
    if keyless:
        for name, value in keyless_auth_headers().items():
            if not _has_header(merged, name):
                merged[name] = value
    elif api_key is not None and not _has_header(merged, "Authorization"):
        merged["Authorization"] = f"Bearer {api_key}"
    name = session_header_for(base_url)
    if name is not None and not _has_header(merged, name):
        merged[name] = session_id_for(base_url, session_id, fallback=session_fallback)
    if not _has_header(merged, MAGPIE_SESSION_HEADER):
        conversation = gateway_session_for(session_id, fallback=session_fallback)
        if conversation is not None:
            merged[MAGPIE_SESSION_HEADER] = conversation
    return merged


__all__ = [
    "APP_ID",
    "DEFAULT_SESSION_PREFIX",
    "KEYLESS_AUTH_PLACEHOLDER",
    "MAGPIE_SESSION_HEADER",
    "OPENCODE_SESSION_HEADER",
    "SESSION_HEADERS_BY_HOST",
    "USER_AGENT_HEADER",
    "app_user_agent",
    "default_session_id",
    "gateway_session_for",
    "keyless_auth_headers",
    "request_headers",
    "session_header_for",
    "session_id_for",
]
