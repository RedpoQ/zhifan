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
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Callable, Mapping, Sequence
from uuid import uuid4

from app.services.agent.agent_store import AgentStore, ProviderCallRecord
from app.services.agent.run_service import AgentError
from app.services.agent.runtime_adapter import RuntimeConfigSnapshot

logger = logging.getLogger(__name__)

SUPPORTED_PROTOCOLS = frozenset({"openai-compatible", "dsh-adapter"})
CAPABILITY_VALUES = frozenset(
    {"stream", "tools", "tools_parallel", "image_input", "reasoning", "json_mode"}
)
USAGE_SOURCE_PROVIDER = "provider"
USAGE_SOURCE_UNKNOWN = "unknown"
COST_SOURCE_ESTIMATED = "estimated"


class ProfileNotConfigured(AgentError):
    code = "MODEL_NOT_CONFIGURED"


class ProfileInvalid(AgentError):
    code = "MODEL_CAPABILITY_UNSUPPORTED"


@dataclass(frozen=True, slots=True)
class ProviderProfile:
    """Configuration for one provider/model a run may freeze."""

    profile_id: str
    provider: str
    model_id: str
    base_url: str
    protocol: str = "openai-compatible"
    credential_ref: str = ""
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
            "capabilities": sorted(self.capabilities),
            "maxOutputTokens": self.max_output_tokens,
            "hasCredentialRef": bool(self.credential_ref),
        }


class ProviderProfileRegistry:
    """In-memory registry; persistence is W0's settings scope, not W2's."""

    def __init__(self, profiles: Sequence[ProviderProfile] = ()) -> None:
        self._profiles: dict[str, ProviderProfile] = {}
        for profile in profiles:
            self.register(profile)

    def register(self, profile: ProviderProfile) -> ProviderProfile:
        profile.validate()
        self._profiles[profile.profile_id] = profile
        return profile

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

    def summary(self, run_id: str) -> dict[str, object]:
        calls = self._store.list_provider_calls(run_id)
        prompt = completion = total = 0
        measured = False
        estimated = 0.0
        currency: str | None = None
        for call in calls:
            if call.usage_source != USAGE_SOURCE_PROVIDER:
                continue
            measured = True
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
            # Unknown stays None: a UI must not print 0 tokens for "no data".
            "promptTokens": prompt if measured else None,
            "completionTokens": completion if measured else None,
            "totalTokens": total if measured else None,
            "cost": round(estimated, 6) if measured and estimated else None,
            "costCurrency": currency,
            "costSource": COST_SOURCE_ESTIMATED if measured and estimated else None,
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
