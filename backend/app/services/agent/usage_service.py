"""Provider profiles and usage accounting.

Two separate concerns that are often conflated:

*``ProviderProfile``* is configuration: which protocol, endpoint and model id a
run may use, plus the *reference* to a stored credential. It never contains a
key. It is deliberately a new type instead of an extension of
``LLMProviderConfig`` so the user's existing key/endpoint/model are untouched.

*``UsageService``* is accounting: one record per provider call, with an honest
``usage_source``. When the provider returns no usage the tokens stay ``None``
and the source is ``unknown`` — never ``0``, because a zero is a measurement and
``unknown`` is the absence of one. A cost is only produced from an explicit
price table and is then labelled ``estimated``.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Callable, Iterable, Mapping, Sequence
from uuid import uuid4

from app.services.agent.agent_store import AgentStore, ProviderCallRecord
from app.services.agent.run_service import AgentError
from app.services.agent.runtime_adapter import RuntimeConfigSnapshot

logger = logging.getLogger(__name__)

SUPPORTED_PROTOCOLS = frozenset({"openai-compatible", "dsh-adapter"})
CAPABILITY_VALUES = frozenset(
    {"stream", "tools", "tools_parallel", "image_input", "reasoning", "json_mode"}
)
# Canonical metric -> accepted wire spellings. Only these keys are read.
TOKEN_KEYS: Mapping[str, tuple[str, ...]] = {
    "prompt": ("prompt_tokens", "promptTokens", "input_tokens"),
    "completion": ("completion_tokens", "completionTokens", "output_tokens"),
    "total": ("total_tokens", "totalTokens"),
}
DEFAULT_CALL_PAGE = 50
MAX_CALL_PAGE = 200

USAGE_SOURCE_PROVIDER = "provider"
USAGE_SOURCE_UNKNOWN = "unknown"
COST_SOURCE_ESTIMATED = "estimated"


class ProfileNotConfigured(AgentError):
    code = "MODEL_NOT_CONFIGURED"


class ProfileInvalid(AgentError):
    code = "MODEL_CAPABILITY_UNSUPPORTED"


# A provider profile records the *name* of the environment variable the runtime
# reads the key from. It never carries the value: the key belongs to the user's
# existing configuration and must not be copied into our records.
API_KEY_ENV_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


@dataclass(frozen=True, slots=True)
class ProviderProfile:
    """Configuration for one provider/model a run may freeze."""

    profile_id: str
    provider: str
    model_id: str
    base_url: str
    protocol: str = "openai-compatible"
    credential_ref: str = ""
    # Name only, e.g. ``MAGPIE_GATEWAY_KEY``; the value is never stored here.
    api_key_env: str | None = None
    capabilities: frozenset[str] = frozenset()
    max_output_tokens: int | None = None
    timeout_seconds: int = 600

    def validate(self) -> None:
        for name, value in (
            ("profile_id", self.profile_id),
            ("provider", self.provider),
            ("model_id", self.model_id),
            ("base_url", self.base_url),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ProfileInvalid(f"provider profile field '{name}' is required")
        if self.protocol not in SUPPORTED_PROTOCOLS:
            raise ProfileInvalid(f"unsupported protocol: {self.protocol}")
        unknown = self.capabilities - CAPABILITY_VALUES
        if unknown:
            raise ProfileInvalid(f"unknown capabilities: {sorted(unknown)}")
        if self.max_output_tokens is not None and self.max_output_tokens <= 0:
            raise ProfileInvalid("max_output_tokens must be positive")
        if self.timeout_seconds <= 0:
            raise ProfileInvalid("timeout_seconds must be positive")
        if self.api_key_env is not None:
            if not API_KEY_ENV_PATTERN.fullmatch(self.api_key_env):
                raise ProfileInvalid(
                    "api_key_env must be an environment variable name, not a value"
                )
        if self.credential_ref and "=" in self.credential_ref:
            # A ref is a locator (secret store target / profile id), never a value.
            raise ProfileInvalid("credential_ref must be a reference, not a key value")

    def snapshot(self) -> RuntimeConfigSnapshot:
        """Freeze this profile into the per-run snapshot.

        ``credential_ref`` is carried as a reference only; the value stays in
        ``secret_store`` and is never copied into the snapshot or a log line.
        """

        self.validate()
        return RuntimeConfigSnapshot(
            provider_profile_id=self.profile_id,
            provider=self.provider,
            model_id=self.model_id,
            base_url=self.base_url,
            credential_ref=self.credential_ref,
            capabilities=frozenset(self.capabilities),
            max_output_tokens=self.max_output_tokens,
            timeout_seconds=self.timeout_seconds,
        )

    def public_view(self) -> dict[str, object]:
        return {
            "profileId": self.profile_id,
            "provider": self.provider,
            "modelId": self.model_id,
            "baseUrl": self.base_url,
            "protocol": self.protocol,
            "apiKeyEnv": self.api_key_env,
            "capabilities": sorted(self.capabilities),
            "maxOutputTokens": self.max_output_tokens,
            "hasCredentialRef": bool(self.credential_ref),
        }


@dataclass(frozen=True, slots=True)
class RegistrationResult:
    """What ``register`` did, so a caller can report "already configured"."""

    profile: ProviderProfile
    created: bool
    replaced: bool


class ProviderProfileRegistry:
    """In-memory registry; persistence is W0's settings scope, not W2's.

    Adding a provider is additive: by default an existing profile id is kept
    untouched and the caller is told nothing changed. Overwriting requires an
    explicit ``replace=True``, so a settings screen cannot silently discard the
    user's configured endpoint, model or credential reference.
    """

    def __init__(self, profiles: Sequence[ProviderProfile] = ()) -> None:
        self._profiles: dict[str, ProviderProfile] = {}
        for profile in profiles:
            self.register(profile)

    def register(
        self, profile: ProviderProfile, *, replace: bool = False
    ) -> RegistrationResult:
        profile.validate()
        existing = self._profiles.get(profile.profile_id)
        if existing is not None and not replace:
            return RegistrationResult(profile=existing, created=False, replaced=False)
        self._profiles[profile.profile_id] = profile
        return RegistrationResult(
            profile=profile, created=existing is None, replaced=existing is not None
        )

    def get(self, profile_id: str) -> ProviderProfile:
        profile = self._profiles.get(profile_id)
        if profile is None:
            raise ProfileNotConfigured(
                f"provider profile '{profile_id}' is not configured",
                detail={"profileId": profile_id},
            )
        return profile

    def list(self) -> tuple[ProviderProfile, ...]:
        return tuple(self._profiles[key] for key in sorted(self._profiles))

    def snapshot(self, profile_id: str) -> RuntimeConfigSnapshot:
        return self.get(profile_id).snapshot()

    def public_views(self) -> list[dict[str, object]]:
        return [profile.public_view() for profile in self.list()]


@dataclass(frozen=True, slots=True)
class PriceEntry:
    """Explicit pricing, required before any cost number is reported."""

    input_per_1k: float
    output_per_1k: float
    currency: str
    price_version: str


def _token(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


@dataclass(frozen=True, slots=True)
class UsagePage:
    calls: tuple[ProviderCallRecord, ...]
    next_cursor: str | None
    has_more: bool

    def to_wire(self) -> dict[str, object]:
        return {
            "calls": [_call_to_wire(call) for call in self.calls],
            "nextCursor": self.next_cursor,
            "hasMore": self.has_more,
        }


def _call_to_wire(record: ProviderCallRecord) -> dict[str, object]:
    return {
        "id": record.id,
        "runId": record.run_id,
        "providerProfileId": record.provider_profile_id,
        "provider": record.provider,
        "modelId": record.model_id,
        "startedAt": record.started_at.isoformat(),
        "endedAt": record.ended_at.isoformat() if record.ended_at else None,
        "durationMs": (
            round((record.ended_at - record.started_at).total_seconds() * 1000)
            if record.ended_at
            else None
        ),
        "status": record.status,
        # ``None`` means "the provider did not report it"; 0 would be a claim.
        "promptTokens": record.prompt_tokens,
        "completionTokens": record.completion_tokens,
        "totalTokens": record.total_tokens,
        "usageSource": record.usage_source,
        "costEstimate": record.cost_estimate,
        "costCurrency": record.cost_currency,
        "priceVersion": record.price_version,
    }


def _cursor_of(record: ProviderCallRecord) -> str:
    return f"{record.started_at.isoformat()}|{record.id}"


def _event_type_and_payload(event: object) -> tuple[str, Mapping[str, object]] | None:
    """Read one stored event as ``(type, payload)`` without importing its class."""

    event_type = getattr(event, "type", None)
    payload = getattr(event, "payload", None)
    if isinstance(event_type, str) and isinstance(payload, Mapping):
        return event_type, payload
    if isinstance(event, Mapping):
        raw_type = event.get("type")
        raw_payload = event.get("payload")
        if isinstance(raw_type, str) and isinstance(raw_payload, Mapping):
            return raw_type, raw_payload
    return None


def _token_dicts(events: Iterable[object]) -> list[dict[str, int]]:
    """Every usage report in the stream, in order, with only measured values."""

    collected: list[dict[str, int]] = []
    for event in events:
        parsed = _event_type_and_payload(event)
        if parsed is None:
            continue
        event_type, payload = parsed
        candidates: list[Mapping[str, object]] = [payload]
        # Adapters nest the numbers one level down (``{"usage": {...}}``).
        nested = payload.get("usage")
        if isinstance(nested, Mapping):
            candidates.append(nested)
        # No event-type whitelist: an adapter may report usage on a step event,
        # a dedicated usage event or the finish chunk. What counts is a measured
        # number under a documented key, not the event's name.
        _ = event_type
        for candidate in candidates:
            measured: dict[str, int] = {}
            for key, aliases in TOKEN_KEYS.items():
                for alias in (key, *aliases):
                    value = candidate.get(alias)
                    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                        measured[key] = value
                        break
            if measured:
                collected.append(measured)
    return collected


def _sum_faithfully(reports: Sequence[Mapping[str, int]], key: str) -> int | None:
    """Sum one metric only when *every* report measured it.

    A partial sum would silently understate the cost, so a missing value in any
    report makes the total ``None`` (unknown) instead of a smaller number.
    """

    if not reports:
        return None
    values: list[int] = []
    for report in reports:
        value = report.get(key)
        if value is None:
            return None
        values.append(value)
    return sum(values)


class UsageService:
    def __init__(
        self,
        store: AgentStore,
        *,
        prices: Mapping[str, PriceEntry] | None = None,
        clock: Callable[[], datetime] | None = None,
        id_factory: Callable[[], str] | None = None,
    ) -> None:
        self._store = store
        self._prices = dict(prices or {})
        self._clock = clock or (lambda: datetime.now(UTC))
        self._new_id = id_factory or (lambda: f"call_{uuid4().hex}")

    def record_call(
        self,
        *,
        run_id: str,
        config: RuntimeConfigSnapshot,
        usage: Mapping[str, object] | None,
        started_at: datetime,
        ended_at: datetime | None = None,
        status: str = "ok",
    ) -> ProviderCallRecord:
        prompt = completion = total = None
        usage_source = USAGE_SOURCE_UNKNOWN
        if isinstance(usage, Mapping):
            # Only the three documented keys are read; anything else is ignored
            # rather than stored as if it were a measurement.
            prompt = _token(usage.get("prompt_tokens", usage.get("promptTokens")))
            completion = _token(
                usage.get("completion_tokens", usage.get("completionTokens"))
            )
            total = _token(usage.get("total_tokens", usage.get("totalTokens")))
            if any(value is not None for value in (prompt, completion, total)):
                usage_source = USAGE_SOURCE_PROVIDER
        cost, currency, price_version = self._estimate(config.model_id, prompt, completion)
        record = ProviderCallRecord(
            id=self._new_id(),
            run_id=run_id,
            provider_profile_id=config.provider_profile_id,
            provider=config.provider,
            model_id=config.model_id,
            started_at=started_at,
            ended_at=ended_at or self._clock(),
            status=status,
            prompt_tokens=prompt,
            completion_tokens=completion,
            total_tokens=total,
            usage_source=usage_source,
            cost_estimate=cost,
            cost_currency=currency,
            price_version=price_version,
        )
        return self._store.record_provider_call(record)

    def record_from_run(
        self,
        *,
        run_id: str,
        config: RuntimeConfigSnapshot | None,
        events: Sequence[object],
        started_at: datetime | None,
        ended_at: datetime | None,
        status: str,
    ) -> ProviderCallRecord:
        """One accounting row per settled run, built from its own events.

        Nothing is invented: a metric is summed only when every usage report in
        the stream measured it, cost comes only from an explicit price table, and
        the model comes from the frozen configuration snapshot.
        """

        reports = _token_dicts(events)
        prompt = _sum_faithfully(reports, "prompt")
        completion = _sum_faithfully(reports, "completion")
        total = _sum_faithfully(reports, "total")
        usage_source = (
            USAGE_SOURCE_PROVIDER
            if any(value is not None for value in (prompt, completion, total))
            else USAGE_SOURCE_UNKNOWN
        )
        model_id = config.model_id if config is not None else "unknown"
        cost, currency, price_version = self._estimate(model_id, prompt, completion)
        record = ProviderCallRecord(
            id=self._new_id(),
            run_id=run_id,
            provider_profile_id=(
                config.provider_profile_id if config is not None else "unknown"
            ),
            provider=config.provider if config is not None else "unknown",
            model_id=model_id,
            started_at=started_at or self._clock(),
            ended_at=ended_at or self._clock(),
            status=status,
            prompt_tokens=prompt,
            completion_tokens=completion,
            total_tokens=total,
            usage_source=usage_source,
            cost_estimate=cost,
            cost_currency=currency,
            price_version=price_version,
        )
        return self._store.record_provider_call(record)

    def page(
        self,
        run_id: str,
        *,
        cursor: str | None = None,
        limit: int = DEFAULT_CALL_PAGE,
    ) -> UsagePage:
        """Keyset page over a run's provider calls (oldest first)."""

        effective = max(1, min(limit, MAX_CALL_PAGE))
        calls = list(self._store.list_provider_calls(run_id))
        if cursor:
            # A stale or foreign cursor must not silently start from the top:
            # an unknown position yields an empty page the caller can notice.
            calls = [call for call in calls if _cursor_of(call) > cursor]
        page = tuple(calls[:effective])
        has_more = len(calls) > len(page)
        next_cursor = _cursor_of(page[-1]) if page and has_more else None
        return UsagePage(calls=page, next_cursor=next_cursor, has_more=has_more)

    def summary(self, run_id: str) -> dict[str, object]:
        calls = self._store.list_provider_calls(run_id)
        prompt = completion = total = 0
        measured = False
        estimated = 0.0
        currency: str | None = None
        partial = False
        for call in calls:
            if call.usage_source != USAGE_SOURCE_PROVIDER:
                # A call nobody measured makes the run total unknowable: the
                # sum of the other calls would understate it.
                partial = True
                continue
            measured = True
            if None in (call.prompt_tokens, call.completion_tokens, call.total_tokens):
                partial = True
            prompt += call.prompt_tokens or 0
            completion += call.completion_tokens or 0
            total += call.total_tokens or 0
            if call.cost_estimate is not None:
                estimated += call.cost_estimate
                currency = currency or call.cost_currency
        return {
            "runId": run_id,
            "calls": len(calls),
            "usageSource": USAGE_SOURCE_PROVIDER if measured else USAGE_SOURCE_UNKNOWN,
            # Unknown stays None: a UI must not print 0 tokens for "no data",
            # and a partial measurement is reported as unknown rather than as a
            # smaller number.
            "promptTokens": prompt if measured and not partial else None,
            "completionTokens": completion if measured and not partial else None,
            "totalTokens": total if measured and not partial else None,
            "cost": round(estimated, 6) if measured and estimated else None,
            "costCurrency": currency,
            "costSource": COST_SOURCE_ESTIMATED if measured and estimated else None,
            "partial": partial,
        }

    def _estimate(
        self, model_id: str, prompt: int | None, completion: int | None
    ) -> tuple[float | None, str | None, str | None]:
        price = self._prices.get(model_id)
        if price is None or prompt is None or completion is None:
            return None, None, None
        value = (prompt / 1000) * price.input_per_1k + (
            completion / 1000
        ) * price.output_per_1k
        return round(value, 6), price.currency, price.price_version


__all__ = [
    "CAPABILITY_VALUES",
    "COST_SOURCE_ESTIMATED",
    "PriceEntry",
    "ProfileInvalid",
    "ProfileNotConfigured",
    "ProviderProfile",
    "ProviderProfileRegistry",
    "SUPPORTED_PROTOCOLS",
    "USAGE_SOURCE_PROVIDER",
    "USAGE_SOURCE_UNKNOWN",
    "UsageService",
]
