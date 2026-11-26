"""The single owner of persisted Agent provider configuration and its prices.

Before this module a provider existed only in ``ProviderProfileRegistry``: an
in-memory object the composition root rebuilt empty on every start, so "which
model does the Agent use" could not survive a restart and prices had no home at
all. This service owns the two SQLite tables from migration 0015
(``agent_providers``, ``agent_model_prices``), the registry projection built from
them, and the one conversion between the stored price unit and the accounting
unit.

Rules this module keeps:

* a credential is a **reference** to ``secret_store`` (one private file per
  provider, target bound to the provider id and base URL); the value is written
  once, never read back into a response and never logged. A provider without a
  credential is legal — a local gateway needs no key.
* the registry always mirrors the table: every write syncs it in the same
  operation, so a deleted provider cannot stay runnable until the next restart.
* prices are stored per **million** tokens (how providers quote them) and
  converted to the accounting's per-1k ``PriceEntry`` in
  :func:`price_entry_from_row` — the only place the unit changes.
* SQL stays in ``app/storage/agent_repository.py``; this module only decides
  rules, transaction boundaries and shape. Writes follow the existing
  ``SqliteAgentStore`` form: one ``BEGIN IMMEDIATE`` per write, commit only after
  every row of that write is in place.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from ipaddress import ip_address
from pathlib import Path
from threading import RLock
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import urljoin, urlparse

import httpx

from app.services import secret_store
from app.services.agent.run_service import AgentError
from app.services.agent.runtime_adapter import ProviderErrorKind
from app.services.agent.usage_service import (
    PriceEntry,
    ProfileInvalid,
    ProviderProfile,
    ProviderProfileRegistry,
)
from app.storage import agent_repository as repo
from app.storage.database import connection, readonly_connection

logger = logging.getLogger(__name__)

# Serializes "write the credential file, then commit the row" inside this process.
# The database's BEGIN IMMEDIATE orders the rows, not the files: two threads
# creating the same provider id could otherwise interleave their file writes and
# leave a committed row pointing at the other thread's key. Cross-process writers
# are handled by the identity check in ``_rollback_credential`` instead (a file
# nobody recognises as its own is never touched).
_WRITE_LOCK = RLock()

PROVIDER_KINDS = frozenset({"api_key", "subscription"})
CREDENTIAL_MASK = "••••••••"

# Outcomes of reading a stored credential for a target. Three values, not a
# ``str | None``: "the user never saved a key" and "the key was saved for
# another endpoint" need different messages and different run diagnostics.
CREDENTIAL_OK = "ok"
CREDENTIAL_MISSING = "missing"
CREDENTIAL_TARGET_MISMATCH = "target_mismatch"
#: The one spelling of a provider credential reference. The runtime adapter
#: resolves this shape; a second literal elsewhere would let a format change
#: silently turn a usable provider into ``no_credential``.
CREDENTIAL_REF_PREFIX = "secret:agent/"
PROBE_TIMEOUT_SECONDS = 8.0
#: The chat probe generates a token, so it gets a longer budget than the list
#: read. Both stay bounded: a probe is a user-facing action, not a background job.
CHAT_PROBE_TIMEOUT_SECONDS = 15.0
#: Storage/wire price unit is per million tokens; accounting multiplies per 1k.
TOKENS_PER_MILLION = 1_000_000
TOKENS_PER_UNIT = 1_000

# ---------------------------------------------------------------------------
# Authentication readiness
# ---------------------------------------------------------------------------
#
# One judgement answers "can a run of this provider authenticate", and every
# surface (the provider list, ``GET /agent/capability``, the connection probe and
# ``model_access``) reads it. The old rule was "a credential reference exists",
# which called a keyless local gateway ready (correct) but also called a
# credential-less DeepSeek provider ready (wrong: the request will be refused).
#
# The mode is decided in this order:
#
# 1. known API-key provider (id/name/host) -> ``api_key``. Identity is checked
#    before the URL so a hosted provider pointed at a local proxy is not
#    downgraded to keyless;
# 2. a **loopback** endpoint -> ``local_no_key`` (Ollama / LM Studio included:
#    their standard endpoints are loopback). A name alone does not grant
#    keyless readiness, so renaming an endpoint cannot flip the answer;
# 3. everything else -> ``custom`` (a user-defined endpoint: without a stored
#    ``auth_mode`` it is assumed to need a key, because a false "ready" is worse
#    than asking for one).
#
# A stored ``auth_mode`` (migration 0023, nullable) is the user's explicit
# declaration and takes precedence over the inference above: ``api_key`` always
# requires a credential, ``local_no_key`` is the keyless opt-in (a LAN Ollama or
# an intranet gateway), ``custom`` keeps the fail-closed default. Rows written
# before 0023 are NULL and keep the old inference, so no old install changes
# meaning without an explicit edit.
#
# A configured-but-unreadable secret is reported first: the user saved something
# and it no longer works, which is a different action from never saving one.

AUTH_MODE_API_KEY = "api_key"
AUTH_MODE_LOCAL_NO_KEY = "local_no_key"
AUTH_MODE_CUSTOM = "custom"
AUTH_MODES = frozenset({AUTH_MODE_API_KEY, AUTH_MODE_LOCAL_NO_KEY, AUTH_MODE_CUSTOM})

AUTH_STATUS_READY = "ready"
AUTH_STATUS_READY_KEYLESS_LOCAL = "ready_keyless_local"
AUTH_STATUS_MISSING_CREDENTIAL = "missing_credential"
AUTH_STATUS_CREDENTIAL_UNREADABLE = "credential_unreadable"
AUTH_STATUS_DISABLED = "disabled"
AUTH_STATUSES = frozenset(
    {
        AUTH_STATUS_READY,
        AUTH_STATUS_READY_KEYLESS_LOCAL,
        AUTH_STATUS_MISSING_CREDENTIAL,
        AUTH_STATUS_CREDENTIAL_UNREADABLE,
        AUTH_STATUS_DISABLED,
    }
)

#: Provider identities whose hosted endpoints authenticate with an API key. The
#: token match is deliberately on the user-visible id/name as well as the host:
#: a provider called "DeepSeek" pointed at a local proxy is still a key provider.
_KEY_REQUIRED_TOKENS = frozenset(
    {
        "anthropic",
        "claude",
        "deepseek",
        "dashscope",
        "gemini",
        "glm",
        "groq",
        "kimi",
        "mimo",
        "minimax",
        "mistral",
        "moonshot",
        "openai",
        "openrouter",
        "perplexity",
        "qwen",
        "siliconflow",
        "xai",
        "xiaomi",
        "zhipu",
    }
)
#: Compact forms that survive a name like ``big model`` / ``silicon flow``.
_KEY_REQUIRED_COMPACT = frozenset({"bigmodel", "siliconflow"})

#: Endpoint suffixes whose API always expects a key.
_KEY_REQUIRED_HOSTS = (
    "anthropic.com",
    "api.groq.com",
    "api.mistral.ai",
    "api.moonshot.cn",
    "api.perplexity.ai",
    "api.siliconflow.cn",
    "api.siliconflow.com",
    "api.together.xyz",
    "api.x.ai",
    "api.xiaomimimo.com",
    "dashscope-intl.aliyuncs.com",
    "dashscope.aliyuncs.com",
    "deepseek.com",
    "generativelanguage.googleapis.com",
    "open.bigmodel.cn",
    "openai.com",
    "openrouter.ai",
)

_TOKEN_SPLIT = re.compile(r"[^a-z0-9]+")


class ProviderNotFound(AgentError):
    code = "RESOURCE_NOT_FOUND"


class ProviderConflict(AgentError):
    """A provider id that already exists (or a price for an unknown provider)."""

    code = "REVISION_CONFLICT"


class ProviderInvalid(AgentError):
    code = "MODEL_CAPABILITY_UNSUPPORTED"


@dataclass(frozen=True, slots=True)
class ProviderAuthReadiness:
    """The one answer to "can a run of this provider authenticate?"

    ``credential_configured`` is the row fact (a reference exists) and
    ``credential_readable`` is whether that reference resolves to a usable
    secret for the current endpoint. They differ for a corrupt/undecryptable
    secret file, which is a real gap but must not be reported as "no key was
    ever saved" - the two need different user action (re-enter vs. check the
    store).
    """

    auth_mode: str
    auth_status: str
    credential_configured: bool
    credential_readable: bool

    @property
    def ready(self) -> bool:
        return self.auth_status in (
            AUTH_STATUS_READY,
            AUTH_STATUS_READY_KEYLESS_LOCAL,
        )

    def to_wire(self) -> dict[str, object]:
        return {
            "authMode": self.auth_mode,
            "authStatus": self.auth_status,
            "credentialConfigured": self.credential_configured,
            "credentialReadable": self.credential_readable,
            # The explicit boolean ``authStatus`` encodes, requested by the UI
            # contract so a consumer never has to interpret the status strings.
            "authentication_ready": self.ready,
        }


def _identifier_tokens(*values: str) -> tuple[set[str], str]:
    tokens: set[str] = set()
    compact = ""
    for value in values:
        if not value:
            continue
        lowered = value.lower()
        tokens.update(part for part in _TOKEN_SPLIT.split(lowered) if part)
        compact += re.sub(r"[^a-z0-9]+", "", lowered)
    return tokens, compact


def _host_of(base_url: str) -> str:
    candidate = base_url.strip()
    if not candidate:
        return ""
    if "://" not in candidate:
        candidate = "http://" + candidate
    try:
        return (urlparse(candidate).hostname or "").strip("[]").lower()
    except ValueError:
        return ""


def _is_loopback_host(host: str) -> bool:
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def _is_known_key_provider(config: "ProviderConfig") -> bool:
    tokens, compact = _identifier_tokens(config.id, config.name)
    if tokens & _KEY_REQUIRED_TOKENS:
        return True
    if any(marker in compact for marker in _KEY_REQUIRED_COMPACT):
        return True
    host = _host_of(config.base_url)
    return any(host == suffix or host.endswith("." + suffix) for suffix in _KEY_REQUIRED_HOSTS)


def _is_local_keyless(config: "ProviderConfig") -> bool:
    """Loopback only: a renameable id/name never grants keyless readiness."""

    return _is_loopback_host(_host_of(config.base_url))


def _auth_mode(config: "ProviderConfig") -> str:
    """Explicit declaration, then hosted identity, then the endpoint.

    A stored ``auth_mode`` is the user's decision (``0023``); a NULL value is an
    old row and falls back to inference. A renameable id/name never *grants*
    keyless readiness on its own.
    """

    if config.auth_mode in AUTH_MODES:
        return config.auth_mode
    if _is_known_key_provider(config):
        return AUTH_MODE_API_KEY
    if _is_local_keyless(config):
        return AUTH_MODE_LOCAL_NO_KEY
    return AUTH_MODE_CUSTOM


def _readiness(
    config: "ProviderConfig", *, readable: bool
) -> ProviderAuthReadiness:
    """Fold mode + credential facts into the single status.

    A configured-but-unreadable secret is reported before the mode: the user
    saved something and it no longer works, which is different from never saving
    one. Without a credential a loopback endpoint and a stored
    ``auth_mode='local_no_key'`` declaration are ready; a known key provider and
    an unclassified endpoint are assumed to need a key (fail-closed).
    ``kind='subscription'`` is deliberately **not** treated as keyless: it means
    "subscription account", not "no credential".
    """

    configured = bool(config.credential_ref)
    mode = _auth_mode(config)
    if configured and not readable:
        status = AUTH_STATUS_CREDENTIAL_UNREADABLE
    elif configured:
        status = AUTH_STATUS_READY
    elif mode == AUTH_MODE_API_KEY:
        status = AUTH_STATUS_MISSING_CREDENTIAL
    elif mode == AUTH_MODE_LOCAL_NO_KEY:
        status = AUTH_STATUS_READY_KEYLESS_LOCAL
    else:
        status = AUTH_STATUS_MISSING_CREDENTIAL
    return ProviderAuthReadiness(
        auth_mode=mode,
        auth_status=status,
        credential_configured=configured,
        credential_readable=readable,
    )


def _disabled_readiness() -> ProviderAuthReadiness:
    """No resolvable provider (old data, no selection): nothing can authenticate."""

    return ProviderAuthReadiness(
        auth_mode=AUTH_MODE_CUSTOM,
        auth_status=AUTH_STATUS_DISABLED,
        credential_configured=False,
        credential_readable=False,
    )


@dataclass(frozen=True, slots=True)
class ProviderModel:
    """One entry of a provider's model catalog."""

    id: str
    name: str
    max_tokens: int | None = None

    def public_view(self) -> dict[str, object]:
        return {"id": self.id, "name": self.name, "maxTokens": self.max_tokens}


@dataclass(frozen=True, slots=True)
class ProviderDraft:
    """What a create/update request resolves to, before it is validated."""

    id: str
    name: str
    kind: str
    protocol: str
    base_url: str
    models: tuple[ProviderModel, ...]
    current_model_id: str | None = None
    #: The explicit declaration from migration 0023 (``None`` = not declared).
    auth_mode: str | None = None
    # ``credential`` is a *value* the caller just typed; it is written to the
    # secret store and never stored on the provider row. ``None`` keeps the
    # stored credential, ``clear_credential`` removes it.
    credential: str | None = None
    clear_credential: bool = False


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    """One persisted provider, exactly as stored."""

    id: str
    name: str
    kind: str
    protocol: str
    base_url: str
    credential_ref: str | None
    models: tuple[ProviderModel, ...]
    current_model_id: str
    created_at: datetime
    updated_at: datetime
    #: The stored declaration; ``None`` on rows written before migration 0023.
    auth_mode: str | None = None

    @property
    def has_credential(self) -> bool:
        return bool(self.credential_ref)

    def current_model(self) -> ProviderModel:
        for model in self.models:
            if model.id == self.current_model_id:
                return model
        raise ProviderInvalid(
            f"provider '{self.id}' has no model '{self.current_model_id}'",
            detail={"providerId": self.id, "modelId": self.current_model_id},
        )

    def profile(self) -> ProviderProfile:
        """The run configuration this provider produces (no credential value)."""

        model = self.current_model()
        return ProviderProfile(
            profile_id=self.id,
            provider=self.name,
            model_id=model.id,
            base_url=self.base_url,
            protocol=self.protocol,
            credential_ref=self.credential_ref or "",
            max_output_tokens=model.max_tokens,
        )

    def public_view(
        self,
        *,
        credential_configured: bool | None = None,
        auth: ProviderAuthReadiness | None = None,
    ) -> dict[str, object]:
        configured = self.has_credential if credential_configured is None else credential_configured
        if auth is not None:
            configured = auth.credential_configured
        return {
            "providerId": self.id,
            "name": self.name,
            "kind": self.kind,
            "protocol": self.protocol,
            "baseUrl": self.base_url,
            "models": [model.public_view() for model in self.models],
            "currentModelId": self.current_model_id,
            # A mask, or null when no credential is stored. The reference itself
            # is not useful to a UI and does not leave the backend.
            "credentialMasked": CREDENTIAL_MASK if configured else None,
            "credentialConfigured": configured,
            # A reference can be stored and still unreadable (corrupt/undecryptable
            # file, or saved for another baseUrl). The two facts are distinct.
            "credentialReadable": (
                auth.credential_readable if auth is not None else configured
            ),
            "authMode": auth.auth_mode if auth is not None else None,
            "authStatus": auth.auth_status if auth is not None else None,
            "authentication_ready": auth.ready if auth is not None else False,
            "createdAt": self.created_at.isoformat(),
            "updatedAt": self.updated_at.isoformat(),
        }


@dataclass(frozen=True, slots=True)
class CredentialWrite:
    """What a credential write did, so a failure can undo exactly that.

    ``previous`` is the record the file held before this call (``None`` when
    there was none) and ``written`` is what this call put there. A rollback must
    compare against ``written`` before touching the file: if the file no longer
    matches, another writer owns it and its value must survive.
    """

    ref: str
    previous: "secret_store.StoredSecret | None"
    written: "secret_store.StoredSecret | None"

    @property
    def wrote(self) -> bool:
        return self.written is not None


@dataclass(frozen=True, slots=True)
class PriceView:
    provider_id: str
    model_id: str
    input_per_mtok: float
    output_per_mtok: float
    currency: str
    price_version: str
    updated_at: datetime

    def to_wire(self) -> dict[str, object]:
        return {
            "providerId": self.provider_id,
            "modelId": self.model_id,
            "inputPerMtok": self.input_per_mtok,
            "outputPerMtok": self.output_per_mtok,
            "currency": self.currency,
            "priceVersion": self.price_version,
            "updatedAt": self.updated_at.isoformat(),
        }


@dataclass(frozen=True, slots=True)
class CredentialResolution:
    """A read-only credential lookup for one provider **and** endpoint.

    ``secret`` is a value, so this object is for the runtime adapter only: it
    must never be returned by an API model, logged, or put into an event. The
    repr is redacted so an accidental ``%r`` in a log line cannot leak it.
    """

    status: str
    secret: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == CREDENTIAL_OK

    def __repr__(self) -> str:
        return (
            f"CredentialResolution(status={self.status!r}, "
            f"secret={'<redacted>' if self.secret is not None else None})"
        )


@dataclass(frozen=True, slots=True)
class ConnectionProbe:
    """What "test connection" actually observed; no credential ever included.

    ``reachable`` is only "the model list answered". ``chat_verified`` is the
    separate fact "a run would actually talk to this model" (#173): a gateway can
    accept the key on ``/models`` and refuse it on ``/chat/completions``, and the
    settings screen used to call that "ready". Three states, never two:

    * ``reachable=False`` - the list could not be read; nothing else was sent.
    * ``reachable=True, chat_verified=False`` - the list is readable, but the chat
      probe was skipped (``chat_message`` says why) or it failed.
    * ``reachable=True, chat_verified=True`` - one real ``max_tokens=1``
      completion came back, which is the only evidence that a run can talk.
    """

    reachable: bool
    http_status: int | None
    latency_ms: int | None
    model_ids: tuple[str, ...]
    message: str
    #: The same readiness the provider list and capability report, so a failed
    #: probe can be explained by "missing key" instead of a bare HTTP status.
    auth: ProviderAuthReadiness | None = None
    #: Did the one-token chat completion succeed?
    chat_verified: bool = False
    #: HTTP status of that chat attempt; ``None`` when it was not made.
    chat_http_status: int | None = None
    #: The chat dimension in one user-facing sentence (empty until attempted).
    chat_message: str = ""
    #: The classified failure code - a frozen domain code such as ``AUTH_INVALID``
    #: or ``MODEL_NOT_ENTITLED`` - so "wrong key" and "no access to this model"
    #: are told apart. ``None`` when the chat succeeded or was skipped.
    chat_error_code: str | None = None

    def to_wire(self) -> dict[str, object]:
        wire: dict[str, object] = {
            "reachable": self.reachable,
            "httpStatus": self.http_status,
            "latencyMs": self.latency_ms,
            "modelIds": list(self.model_ids),
            "message": self.message,
            "chatVerified": self.chat_verified,
            "chatHttpStatus": self.chat_http_status,
            "chatMessage": self.chat_message,
            "chatErrorCode": self.chat_error_code,
        }
        if self.auth is not None:
            wire.update(self.auth.to_wire())
        return wire


@dataclass(frozen=True, slots=True)
class _ChatVerification:
    """The outcome of the one chat request a probe makes (never a credential)."""

    verified: bool
    http_status: int | None
    #: One user-facing sentence; the probe's ``message`` when the chat did not work.
    message: str
    #: Classified domain code, ``None`` on success or when the probe was skipped.
    error_code: str | None


# ---------------------------------------------------------------------------
# Row <-> record
# ---------------------------------------------------------------------------


def _text(value: datetime | None) -> str | None:
    if value is None:
        return None
    aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return aware.astimezone(UTC).isoformat()


def _time(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def _models_from_json(text: str) -> tuple[ProviderModel, ...]:
    raw = json.loads(text or "[]")
    models: list[ProviderModel] = []
    for entry in raw if isinstance(raw, list) else []:
        if not isinstance(entry, Mapping):
            continue
        model_id = entry.get("id")
        if not isinstance(model_id, str) or not model_id.strip():
            raise ProviderInvalid("every model needs an id")
        name = entry.get("name")
        max_tokens = entry.get("maxTokens")
        models.append(
            ProviderModel(
                id=model_id,
                name=name if isinstance(name, str) and name.strip() else model_id,
                max_tokens=(
                    max_tokens
                    if isinstance(max_tokens, int)
                    and not isinstance(max_tokens, bool)
                    and max_tokens > 0
                    else None
                ),
            )
        )
    return tuple(models)


def _models_to_json(models: Iterable[ProviderModel]) -> str:
    return json.dumps([model.public_view() for model in models], ensure_ascii=False)


def _config(row: Mapping[str, Any]) -> ProviderConfig:
    models = _models_from_json(row["models_json"])
    current = row["current_model_id"]
    if not isinstance(current, str) or not current:
        current = models[0].id if models else ""
    return ProviderConfig(
        id=row["id"],
        name=row["name"],
        kind=row["kind"],
        protocol=row["protocol"],
        base_url=row["base_url"],
        credential_ref=row["credential_ref"],
        # Old databases (or a row written before 0023) simply have no value;
        # an unknown value is treated as "not declared" instead of failing a read.
        auth_mode=(
            row.get("auth_mode") if row.get("auth_mode") in AUTH_MODES else None
        ),
        models=models,
        current_model_id=current,
        created_at=_time(row["created_at"]),  # type: ignore[arg-type]
        updated_at=_time(row["updated_at"]),  # type: ignore[arg-type]
    )


def _price_view(row: Mapping[str, Any]) -> PriceView:
    return PriceView(
        provider_id=row["provider_id"],
        model_id=row["model_id"],
        input_per_mtok=float(row["input_per_mtok"]),
        output_per_mtok=float(row["output_per_mtok"]),
        currency=row["currency"],
        price_version=row["price_version"],
        updated_at=_time(row["updated_at"]),  # type: ignore[arg-type]
    )


def price_entry_from_row(row: Mapping[str, Any]) -> PriceEntry:
    """The **only** place the stored per-million price becomes per-1k.

    ``PriceEntry`` is the accounting unit (``estimate_cost`` multiplies
    ``tokens / 1000``), while providers quote and the API returns per million.
    Keeping the conversion here means no other module can drift by a factor of
    1000 — the failure that would make every cost report silently wrong.
    """

    factor = TOKENS_PER_MILLION / TOKENS_PER_UNIT
    return PriceEntry(
        provider_id=row["provider_id"],
        model_id=row["model_id"],
        input_per_1k=float(row["input_per_mtok"]) / factor,
        output_per_1k=float(row["output_per_mtok"]) / factor,
        currency=row["currency"],
        price_version=row["price_version"],
    )


def _number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProviderInvalid(f"{field} must be a number")
    if value < 0:
        raise ProviderInvalid(f"{field} must not be negative")
    return float(value)


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class ProviderConfigService:
    """Provider configuration, prices and the registry projection."""

    def __init__(
        self,
        *,
        db_path: Path | str,
        registry: ProviderProfileRegistry | None = None,
        clock: Callable[[], datetime] | None = None,
        secret_dir: Path | None = None,
        http_client: Callable[..., Any] | None = None,
    ) -> None:
        self._db_path = Path(db_path)
        self._registry = registry or ProviderProfileRegistry()
        self._clock = clock or (lambda: datetime.now(UTC))
        self._secret_dir = secret_dir
        self._http_client = http_client or httpx.Client

    @property
    def registry(self) -> ProviderProfileRegistry:
        return self._registry

    # -- reads -----------------------------------------------------------
    def list(self) -> tuple[ProviderConfig, ...]:
        with readonly_connection(self._db_path) as conn:
            rows = repo.list_agent_providers(conn)
        return tuple(_config(row) for row in rows)

    def get(self, provider_id: str) -> ProviderConfig:
        with readonly_connection(self._db_path) as conn:
            row = repo.get_agent_provider(conn, provider_id)
        if row is None:
            raise ProviderNotFound(
                f"provider '{provider_id}' is not configured",
                detail={"providerId": provider_id},
            )
        return _config(row)

    def public_views(self) -> list[dict[str, object]]:
        return [
            config.public_view(auth=self.auth_readiness_for(config))
            for config in self.list()
        ]

    def public_view(self, provider_id: str) -> dict[str, object]:
        """One provider with the same auth facts the list and capability report."""

        config = self.get(provider_id)
        return config.public_view(auth=self.auth_readiness_for(config))

    # -- authentication readiness ----------------------------------------
    def auth_readiness_for(self, config: ProviderConfig) -> ProviderAuthReadiness:
        """The single readiness judgement for a persisted provider."""

        return _readiness(config, readable=self.credential_readable(config))

    def auth_readiness(self, provider_id: str) -> ProviderAuthReadiness:
        """Readiness by id; an unknown/unreadable provider is ``disabled`` instead
        of an exception, because the capability read must always answer."""

        try:
            config = self.get(provider_id)
        except (AgentError, sqlite3.Error, OSError):
            return _disabled_readiness()
        return self.auth_readiness_for(config)

    # -- credential reads ------------------------------------------------
    def credential_readable(self, config: ProviderConfig) -> bool:
        """Whether this provider *stores* a credential whose file is readable.

        This is the "a key is stored and usable" fact — the same one the settings
        list shows per row. It is deliberately **not** "the provider can
        authenticate": a local gateway has no credential at all and still works
        (``credential_ref IS NULL`` is a legal state, migration 0015). Capability
        asks :meth:`authentication_ready`, which folds that state in.
        """

        if not config.credential_ref:
            return False
        try:
            return self._read_credential(config.id, config.base_url) is not None
        except AgentError:
            # An id that cannot even be used as a credential filename (only
            # reachable by editing the database) is "no readable credential", not
            # a failed capability read.
            return False

    def authentication_ready(self, provider_id: str) -> bool:
        """Whether a run of this provider can authenticate — keyless included.

        Delegates to :meth:`auth_readiness` so the list, the capability endpoint,
        the connection probe and ``model_access`` can never disagree:

        * a known API-key provider with no reference is **not** ready
          (``missing_credential``) - the remote request will be refused;
        * a local runner / loopback endpoint with no reference **is** ready
          (``ready_keyless_local``) - the run path sends no key and succeeds;
        * a reference that no longer resolves is not ready
          (``credential_unreadable``), even though a reference exists;
        * a user-defined endpoint with no reference is ready: HTTPS alone is not
          evidence that a key is required.
        """

        return self.auth_readiness(provider_id).ready

    def credential_value(self, config: ProviderConfig) -> str | None:
        """The secret an outbound compatibility probe authenticates with.

        Never logged, never returned to a caller: the only consumer is the probe
        path in ``app/api/desktop_config.py``, and the target binding is the same
        one a run uses, so a key saved for another endpoint is not sent to this
        one.
        """

        if not config.credential_ref:
            return None
        return self._read_credential(config.id, config.base_url)

    def credential_path(self, provider_id: str) -> Path:
        """Where this provider's credential file lives (path validity included)."""

        return self._secret_path(provider_id)

    def credential_target(self, provider_id: str, base_url: str) -> dict[str, str]:
        """The secret-store target a credential for this endpoint is bound to."""

        return self._credential_target(provider_id, base_url.strip().rstrip("/"))

    # -- registry projection ---------------------------------------------
    def profiles(self) -> tuple[ProviderProfile, ...]:
        return tuple(config.profile() for config in self.list())

    def sync_registry(self) -> None:
        """Make the in-memory registry mirror the persisted configuration."""

        self._registry.sync(self.profiles())

    # -- writes ----------------------------------------------------------
    def create(self, draft: ProviderDraft) -> ProviderConfig:
        provider_id = self._require_id(draft.id)
        profiles = self._validated(draft, provider_id)
        with _WRITE_LOCK:
            # Decide a duplicate *before* writing anything: sending the same
            # provider again (a double click, a re-add) must not touch the
            # credential of the provider that already exists. The check inside the
            # write transaction below stays the authoritative one.
            if self._exists(provider_id):
                raise ProviderConflict(
                    f"provider '{provider_id}' already exists",
                    detail={"providerId": provider_id},
                )
            now = self._clock()
            # Cross-resource order (ARCHITECTURE_CONTRACT §6): the credential file
            # is the named artifact written first, the row commits after it, and a
            # failed commit undoes exactly this call's write.
            write = self._write_credential(provider_id, draft, profiles.base_url)
            try:
                with connection(self._db_path) as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    if repo.get_agent_provider(conn, provider_id) is not None:
                        raise ProviderConflict(
                            f"provider '{provider_id}' already exists",
                            detail={"providerId": provider_id},
                        )
                    try:
                        repo.insert_agent_provider(
                            conn,
                            id=provider_id,
                            name=draft.name.strip(),
                            kind=draft.kind,
                            protocol=draft.protocol,
                            base_url=draft.base_url.strip().rstrip("/"),
                            credential_ref=write.ref or None,
                            models_json=_models_to_json(draft.models),
                            current_model_id=profiles.model_id,
                            created_at=_text(now),  # type: ignore[arg-type]
                            updated_at=_text(now),  # type: ignore[arg-type]
                            auth_mode=draft.auth_mode,
                        )
                    except sqlite3.IntegrityError as exc:
                        raise ProviderInvalid(
                            f"provider '{provider_id}' was rejected: {exc}"
                        ) from exc
                    # The first provider becomes the one a run uses, in the same
                    # transaction that creates it, so the settings screen never
                    # shows "a provider exists but nothing is selected". The
                    # UPDATE is conditional (``active_provider_id IS NULL``): a
                    # second create can never steal a selection the user made.
                    repo.set_active_provider_if_unset(
                        conn, provider_id=provider_id, updated_at=_text(now)  # type: ignore[arg-type]
                    )
                    conn.commit()
            except BaseException:
                self._rollback_credential(provider_id, write=write)
                raise
        self.sync_registry()
        return self.get(provider_id)

    def update(self, provider_id: str, draft: ProviderDraft) -> ProviderConfig:
        with _WRITE_LOCK:
            # Reading first means a missing provider fails before any file write.
            current = self.get(provider_id)
            profiles = self._validated(draft, provider_id)
            now = self._clock()
            write = self._write_credential(provider_id, draft, profiles.base_url)
            credential_ref = write.ref or (
                None if draft.clear_credential else current.credential_ref
            )
            try:
                with connection(self._db_path) as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    # The row is re-read inside the write transaction: a provider
                    # deleted between the read above and this write must not be
                    # resurrected.
                    if repo.get_agent_provider(conn, provider_id) is None:
                        raise ProviderNotFound(
                            f"provider '{provider_id}' is not configured",
                            detail={"providerId": provider_id},
                        )
                    try:
                        repo.update_agent_provider(
                            conn,
                            id=provider_id,
                            name=draft.name.strip(),
                            kind=draft.kind,
                            protocol=draft.protocol,
                            base_url=draft.base_url.strip().rstrip("/"),
                            credential_ref=credential_ref,
                            models_json=_models_to_json(draft.models),
                            current_model_id=profiles.model_id,
                            updated_at=_text(now),  # type: ignore[arg-type]
                            # Omitting the field keeps the stored declaration, so an
                            # old client cannot silently clear a newer setting.
                            auth_mode=(
                                draft.auth_mode
                                if draft.auth_mode is not None
                                else current.auth_mode
                            ),
                        )
                    except sqlite3.IntegrityError as exc:
                        raise ProviderInvalid(
                            f"provider '{provider_id}' was rejected: {exc}"
                        ) from exc
                    conn.commit()
            except BaseException:
                self._rollback_credential(provider_id, write=write)
                raise
            if draft.clear_credential:
                self._delete_credential_file(provider_id)
        self.sync_registry()
        return self.get(provider_id)

    def delete(self, provider_id: str) -> None:
        with _WRITE_LOCK:
            with connection(self._db_path) as conn:
                conn.execute("BEGIN IMMEDIATE")
                if repo.get_agent_provider(conn, provider_id) is None:
                    raise ProviderNotFound(
                        f"provider '{provider_id}' is not configured",
                        detail={"providerId": provider_id},
                    )
                # Prices are removed by the foreign key's ON DELETE CASCADE.
                repo.delete_agent_provider(conn, provider_id)
                conn.commit()
            self._delete_credential_file(provider_id)
        self.sync_registry()

    # -- prices ----------------------------------------------------------
    def set_price(
        self,
        provider_id: str,
        *,
        model_id: str,
        input_per_mtok: object,
        output_per_mtok: object,
        currency: object,
        price_version: object,
    ) -> PriceView:
        self.get(provider_id)  # an existing provider is a precondition
        if not isinstance(model_id, str) or not model_id.strip():
            raise ProviderInvalid("modelId is required")
        if not isinstance(currency, str) or not currency.strip():
            raise ProviderInvalid("currency is required")
        if not isinstance(price_version, str) or not price_version.strip():
            raise ProviderInvalid("priceVersion is required")
        row = {
            "provider_id": provider_id,
            "model_id": model_id,
            "input_per_mtok": _number(input_per_mtok, "inputPerMtok"),
            "output_per_mtok": _number(output_per_mtok, "outputPerMtok"),
        }
        now = self._clock()
        with connection(self._db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo.upsert_agent_model_price(
                conn,
                provider_id=provider_id,
                model_id=model_id,
                input_per_mtok=row["input_per_mtok"],  # type: ignore[arg-type]
                output_per_mtok=row["output_per_mtok"],  # type: ignore[arg-type]
                currency=currency.strip(),
                price_version=price_version.strip(),
                updated_at=_text(now),  # type: ignore[arg-type]
            )
            conn.commit()
        return PriceView(
            provider_id=provider_id,
            model_id=model_id,
            input_per_mtok=row["input_per_mtok"],  # type: ignore[arg-type]
            output_per_mtok=row["output_per_mtok"],  # type: ignore[arg-type]
            currency=currency.strip(),
            price_version=price_version.strip(),
            updated_at=now,
        )

    def list_prices(self, provider_id: str) -> tuple[PriceView, ...]:
        self.get(provider_id)
        with readonly_connection(self._db_path) as conn:
            rows = repo.list_agent_model_prices(conn, provider_id)
        return tuple(_price_view(row) for row in rows)

    def delete_price(self, provider_id: str, model_id: str) -> None:
        with connection(self._db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            removed = repo.delete_agent_model_price(
                conn, provider_id=provider_id, model_id=model_id
            )
            conn.commit()
        if removed == 0:
            raise ProviderNotFound(
                f"provider '{provider_id}' has no price for model '{model_id}'",
                detail={"providerId": provider_id, "modelId": model_id},
            )

    def lookup(self, provider_id: str, model_id: str) -> PriceEntry | None:
        """The accounting's price source (``usage_service.PriceSource``).

        A missing table or an unreadable database yields "no price" rather than
        an exception: accounting must not break a finished run, and an absent
        price is already the honest "unpriced" state. It is never turned into 0.
        """

        try:
            with readonly_connection(self._db_path) as conn:
                row = repo.get_agent_model_price(
                    conn, provider_id=provider_id, model_id=model_id
                )
        except (sqlite3.Error, OSError) as exc:
            logger.warning("price lookup failed for %s/%s: %s", provider_id, model_id, exc)
            return None
        return None if row is None else price_entry_from_row(row)

    # -- runtime credential read -----------------------------------------
    def resolve_credential(
        self, provider_id: str, *, base_url: str
    ) -> CredentialResolution:
        """Read the stored credential **for this exact target**, read-only.

        This is the runtime adapter's one entry point to the credential value.
        The owner of the target rule is still this module (``_credential_target``),
        so an adapter cannot invent a second notion of "the same endpoint". A
        key saved for another ``baseUrl`` is reported as a mismatch instead of
        being sent, which is what makes changing the endpoint safe.

        Never log the returned value and never copy it into a response.
        """

        record = self._load_credential(provider_id)
        if record is None:
            return CredentialResolution(CREDENTIAL_MISSING)
        expected = self._credential_target(
            provider_id, base_url.strip().rstrip("/")
        )
        if record.target != expected:
            logger.warning(
                "stored credential for provider %s targets another endpoint",
                provider_id,
            )
            return CredentialResolution(CREDENTIAL_TARGET_MISMATCH)
        return CredentialResolution(CREDENTIAL_OK, record.secret)

    # -- connection test -------------------------------------------------
    def test_connection(self, provider_id: str) -> ConnectionProbe:
        """Ask the provider two things: is the model list readable, can we talk.

        This is an explicit user action, so real requests are made: the model
        list, and then - only if the list answered - one ``max_tokens=1``
        completion. The second request is what makes "ready" honest (#173): a
        gateway can accept the key on ``/models`` and refuse it for chat, and the
        settings screen used to report that as reachable.

        The credential is read from the secret store for this call only, through
        the same :meth:`resolve_credential` entry point a run uses, and is never
        part of the result or a log line; a provider with no credential is probed
        without an ``Authorization`` header (a local gateway needs none).
        """

        config = self.get(provider_id)
        # One credential read per probe: the same value decides both readiness and
        # the Authorization header. An unconfigured or target-mismatched secret is
        # ``None`` here, so it is never sent.
        resolution = (
            self.resolve_credential(provider_id, base_url=config.base_url)
            if config.credential_ref
            else CredentialResolution(CREDENTIAL_MISSING)
        )
        secret = resolution.secret if resolution.ok else None
        readiness = _readiness(config, readable=secret is not None)
        headers = {"Accept": "application/json"}
        if secret:
            headers["Authorization"] = f"Bearer {secret}"
        url = urljoin(config.base_url.rstrip("/") + "/", "models")
        started = self._clock()
        try:
            with self._http_client(timeout=PROBE_TIMEOUT_SECONDS) as client:
                response = client.get(url, headers=headers)
                latency = int((self._clock() - started).total_seconds() * 1000)
                status = response.status_code
                if status >= 400:
                    # A refused list read is not a chat problem, so the chat probe
                    # is skipped: the request would fail for the same reason.
                    return ConnectionProbe(
                        reachable=False,
                        http_status=status,
                        latency_ms=latency,
                        model_ids=(),
                        message=f"the provider answered HTTP {status}",
                        auth=readiness,
                    )
                chat = self._chat_probe(
                    client, config, headers, readiness=readiness
                )
                return ConnectionProbe(
                    reachable=True,
                    http_status=status,
                    latency_ms=latency,
                    model_ids=_model_ids(response),
                    message=(
                        f"HTTP {status}，对话可用" if chat.verified else chat.message
                    ),
                    auth=readiness,
                    chat_verified=chat.verified,
                    chat_http_status=chat.http_status,
                    chat_message=chat.message,
                    chat_error_code=chat.error_code,
                )
        except httpx.HTTPError as exc:
            # The exception text can embed the URL, never the header value.
            return ConnectionProbe(
                reachable=False,
                http_status=None,
                latency_ms=None,
                model_ids=(),
                message=f"the provider could not be reached: {type(exc).__name__}",
                auth=readiness,
            )

    def _chat_probe(
        self,
        client: Any,
        config: ProviderConfig,
        headers: Mapping[str, str],
        *,
        readiness: ProviderAuthReadiness,
    ) -> "_ChatVerification":
        """One ``max_tokens=1`` completion; the only proof a run can talk.

        Two states are not worth a request, and both are the same judgement the
        run path already makes before it starts a runtime:

        * no current model - there is nothing to ask for;
        * :attr:`ProviderAuthReadiness.ready` is false - ``run`` refuses this
          configuration (``run_credential_delivery.resolve_snapshot_credential``)
          rather than send an unauthenticated request, so a 401 here would read
          as "the key was refused" when in fact none was sent (#173).
        """

        if not config.current_model_id:
            return _ChatVerification(
                verified=False,
                http_status=None,
                message="模型列表可读，未验证对话：没有当前模型",
                error_code=None,
            )
        if not readiness.ready:
            return _ChatVerification(
                verified=False,
                http_status=None,
                message="模型列表可读，未验证对话：缺少可用凭据",
                error_code=None,
            )
        url = urljoin(config.base_url.rstrip("/") + "/", "chat/completions")
        body = {
            "model": config.current_model_id,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 1,
        }
        try:
            response = client.post(
                url,
                headers=headers,
                json=body,
                timeout=CHAT_PROBE_TIMEOUT_SECONDS,
            )
        except httpx.HTTPError as exc:
            # The same classifier a run uses, so both report one code per cause.
            error_code, _kind = _classify_chat_failure(
                message=None, http_status=None, model_id=config.current_model_id
            )
            return _ChatVerification(
                verified=False,
                http_status=None,
                message=(
                    "模型列表可读，但对话请求没有拿到响应"
                    f"（{type(exc).__name__}）"
                ),
                error_code=error_code,
            )
        status = response.status_code
        if status < 400:
            return _ChatVerification(
                verified=True,
                http_status=status,
                message=f"HTTP {status}，对话可用",
                error_code=None,
            )
        error_code, kind = _classify_chat_failure(
            message=_upstream_error_text(response),
            http_status=status,
            model_id=config.current_model_id,
        )
        return _ChatVerification(
            verified=False,
            http_status=status,
            message=_chat_failure_message(kind, status),
            error_code=error_code,
        )

    # -- validation ------------------------------------------------------
    def _require_id(self, provider_id: str) -> str:
        if not isinstance(provider_id, str) or not provider_id.strip():
            raise ProviderInvalid("providerId is required")
        return provider_id.strip()

    def _validated(self, draft: ProviderDraft, provider_id: str) -> ProviderProfile:
        if draft.kind not in PROVIDER_KINDS:
            raise ProviderInvalid(
                f"unsupported provider kind: {draft.kind}",
                detail={"allowed": sorted(PROVIDER_KINDS)},
            )
        if not isinstance(draft.name, str) or not draft.name.strip():
            raise ProviderInvalid("name is required")
        if not draft.models:
            raise ProviderInvalid("a provider needs at least one model")
        model_ids = [model.id for model in draft.models]
        if len(set(model_ids)) != len(model_ids):
            raise ProviderInvalid("model ids must be unique")
        current = draft.current_model_id or model_ids[0]
        if current not in model_ids:
            raise ProviderInvalid(
                f"currentModelId '{current}' is not in the provider's models",
                detail={"providerId": provider_id},
            )
        if draft.credential is not None and draft.clear_credential:
            raise ProviderInvalid("a request cannot set and clear the credential at once")
        if draft.auth_mode is not None and draft.auth_mode not in AUTH_MODES:
            raise ProviderInvalid(
                f"unsupported authMode: {draft.auth_mode}",
                detail={"allowed": sorted(AUTH_MODES)},
            )
        if draft.credential is not None and not draft.credential.strip():
            raise ProviderInvalid("an empty credential is not a credential; clear it instead")
        # The profile owns the endpoint/protocol/credential-ref rules, so the same
        # validation the runtime uses applies at write time (no second copy).
        profile = ProviderProfile(
            profile_id=provider_id,
            provider=draft.name.strip(),
            model_id=current,
            base_url=draft.base_url,
            protocol=draft.protocol,
            credential_ref="pending" if draft.credential else "",
            max_output_tokens=next(
                (model.max_tokens for model in draft.models if model.id == current), None
            ),
        )
        try:
            profile.validate()
        except ProfileInvalid as exc:
            # One error type leaves this service for a bad configuration, while
            # the profile stays the owner of what "valid" means.
            raise ProviderInvalid(str(exc)) from exc
        return profile

    # -- credentials -----------------------------------------------------
    def _secret_path(self, provider_id: str) -> Path:
        directory = self._secret_dir or (Path.home() / ".zhifan" / "agent-providers")
        # The id names the credential file, so it must not be able to escape the
        # directory or alias another provider's file.
        unsafe = any(character in provider_id for character in ("/", "\\", "\0"))
        if unsafe or provider_id.startswith("."):
            raise ProviderInvalid(
                "providerId cannot be used as a credential filename",
                detail={"providerId": provider_id},
            )
        return directory / f"{provider_id}.json"

    def _credential_target(self, provider_id: str, base_url: str) -> dict[str, str]:
        # ``secret_store`` binds a stored credential to its target, so a key saved
        # for one endpoint cannot be silently sent to another.
        return {"provider": provider_id, "base_url": base_url}

    def _write_credential(
        self, provider_id: str, draft: ProviderDraft, base_url: str
    ) -> CredentialWrite:
        """Write the credential file, remembering what it held and what it holds.

        Reading the previous record here (not in the caller) keeps "what did this
        call overwrite" in one place, so a rollback can never guess.
        """

        if draft.credential is None:
            return CredentialWrite(ref="", previous=None, written=None)
        path = self._secret_path(provider_id)
        target = self._credential_target(provider_id, base_url.strip().rstrip("/"))
        previous = self._load_credential(provider_id)
        try:
            secret_store.save_secret(path, draft.credential.strip(), target)
        except secret_store.SecretStoreError as exc:
            raise ProviderInvalid(f"the credential could not be stored: {exc}") from exc
        written = self._load_credential(provider_id)
        if written is None:
            # ``save_secret`` verifies its own write, so this is a hard failure and
            # not something a later rollback could reason about.
            raise ProviderInvalid("the stored credential could not be verified")
        return CredentialWrite(
            ref=f"{CREDENTIAL_REF_PREFIX}{provider_id}",
            previous=previous,
            written=written,
        )

    def _read_credential(self, provider_id: str, base_url: str) -> str | None:
        """Read the stored credential for this exact target, or ``None``."""

        path = self._secret_path(provider_id)
        try:
            record = secret_store.load_record(path)
        except secret_store.SecretStoreError as exc:
            logger.warning("agent provider credential could not be loaded: %s", exc)
            return None
        if record is None:
            return None
        # A credential saved for another endpoint is not sent to this one.
        if record.target != self._credential_target(
            provider_id, base_url.strip().rstrip("/")
        ):
            logger.warning(
                "stored credential for provider %s targets another endpoint", provider_id
            )
            return None
        return record.secret

    def _load_credential(self, provider_id: str) -> secret_store.StoredSecret | None:
        path = self._secret_path(provider_id)
        try:
            return secret_store.load_record(path)
        except secret_store.SecretStoreError:
            return None

    def _rollback_credential(self, provider_id: str, *, write: CredentialWrite) -> None:
        """Undo **only** the artifact this call wrote (ARCHITECTURE_CONTRACT §6).

        Two guards, because deleting the wrong file loses a live credential:

        * the file on disk must still be exactly what this call wrote. If it is
          not, another writer owns it and its value must survive untouched.
        * a fresh file (no ``previous``) is not removed when a committed provider
          row now references it. The path is the reference, so a row that exists
          after our failure belongs to a concurrent winner, and their row would
          otherwise point at nothing.
        """

        if not write.wrote or write.written is None:
            return
        current = self._load_credential(provider_id)
        mine = (
            current is not None
            and current.secret == write.written.secret
            and current.target == write.written.target
        )
        if not mine:
            logger.warning(
                "not rolling back the credential of provider %s: another writer owns the file",
                provider_id,
            )
            return
        path = self._secret_path(provider_id)
        try:
            if write.previous is None:
                if self._row_references_credential(provider_id):
                    logger.warning(
                        "keeping the credential of provider %s: a committed row references it",
                        provider_id,
                    )
                    return
                secret_store.delete_secret(path)
            else:
                secret_store.save_secret(
                    path, write.previous.secret, write.previous.target
                )
        except secret_store.SecretStoreError as exc:
            logger.warning("agent provider credential could not be rolled back: %s", exc)

    def _exists(self, provider_id: str) -> bool:
        """Read-only existence check, used to reject a duplicate before writing."""

        with readonly_connection(self._db_path) as conn:
            return repo.get_agent_provider(conn, provider_id) is not None

    def _row_references_credential(self, provider_id: str) -> bool:
        with readonly_connection(self._db_path) as conn:
            row = repo.get_agent_provider(conn, provider_id)
        return bool(row is not None and row["credential_ref"])

    def _delete_credential_file(self, provider_id: str) -> None:
        path = self._secret_path(provider_id)
        try:
            secret_store.delete_secret(path)
        except secret_store.SecretStoreError as exc:
            logger.warning("agent provider credential could not be removed: %s", exc)


def _upstream_error_text(response: Any) -> str:
    """The provider's own error text, for classification only - never re-shown.

    Bounded because an error body can be huge, and read from the documented
    OpenAI error shape first: the probe's own messages are fixed sentences, so
    nothing the provider echoes ends up in a result a user or a test sees.
    """

    try:
        body = response.json()
    except ValueError:
        return ""
    error = body.get("error") if isinstance(body, Mapping) else None
    message = error.get("message") if isinstance(error, Mapping) else None
    return message[:500] if isinstance(message, str) else ""


def _classify_chat_failure(
    *, message: str | None, http_status: int | None, model_id: str
) -> tuple[str, ProviderErrorKind]:
    """Reuse the runtime's classifier so a probe and a run agree on 401/404.

    A second copy of the "status beats message" rules here would let the probe
    call a failure ``AUTH_INVALID`` while the run calls the same answer
    ``MODEL_NOT_ENTITLED`` (ARCHITECTURE_CONTRACT §5). The import is local on
    purpose: ``dsh_runtime`` imports ``run_credential_delivery``, which imports
    this module, so a module-level import would close that cycle at init time.
    """

    from app.services.agent.dsh_runtime import classify_provider_error

    failure = classify_provider_error(
        message=message, http_status=http_status, model_id=model_id
    )
    return failure.domain_code, failure.kind


def _chat_failure_message(kind: ProviderErrorKind, status: int | None) -> str:
    """The one sentence a user sees for a chat that was attempted and refused.

    "The key was refused" and "this key has no access to this model" are
    different actions (re-enter the key vs. pick another model), so they never
    share a sentence.
    """

    if kind is ProviderErrorKind.AUTH_INVALID:
        return f"模型列表可读，但对话被拒（HTTP {status or 401}）"
    if kind in (
        ProviderErrorKind.MODEL_NOT_ENTITLED,
        ProviderErrorKind.MODEL_NOT_CONFIGURED,
    ):
        return "模型列表可读，但当前模型不可用"
    if status is None:
        return "模型列表可读，但对话失败"
    return f"模型列表可读，但对话失败（HTTP {status}）"


def _model_ids(response: Any) -> tuple[str, ...]:
    """Model ids from an OpenAI-compatible ``/models`` body, if it has any."""

    try:
        body = response.json()
    except ValueError:
        return ()
    data = body.get("data") if isinstance(body, Mapping) else None
    if not isinstance(data, list):
        return ()
    ids: list[str] = []
    for entry in data:
        identifier = entry.get("id") if isinstance(entry, Mapping) else None
        if isinstance(identifier, str) and identifier:
            ids.append(identifier)
    return tuple(ids)


__all__ = [
    "AUTH_MODES",
    "AUTH_MODE_API_KEY",
    "AUTH_MODE_CUSTOM",
    "AUTH_MODE_LOCAL_NO_KEY",
    "AUTH_STATUSES",
    "AUTH_STATUS_CREDENTIAL_UNREADABLE",
    "AUTH_STATUS_DISABLED",
    "AUTH_STATUS_MISSING_CREDENTIAL",
    "AUTH_STATUS_READY",
    "AUTH_STATUS_READY_KEYLESS_LOCAL",
    "CREDENTIAL_MASK",
    "CREDENTIAL_REF_PREFIX",
    "CREDENTIAL_MISSING",
    "CREDENTIAL_OK",
    "CREDENTIAL_TARGET_MISMATCH",
    "ConnectionProbe",
    "CredentialResolution",
    "CredentialWrite",
    "PROVIDER_KINDS",
    "PriceView",
    "ProviderConfig",
    "ProviderConfigService",
    "ProviderAuthReadiness",
    "ProviderConflict",
    "ProviderDraft",
    "ProviderInvalid",
    "ProviderModel",
    "ProviderNotFound",
    "TOKENS_PER_MILLION",
    "TOKENS_PER_UNIT",
    "price_entry_from_row",
]
