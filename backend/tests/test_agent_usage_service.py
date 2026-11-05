"""Provider profiles and usage accounting (W2-07).

Covers the two rules that are easy to get wrong: a profile records the *name* of
the credential variable and never the value, and adding one never overwrites an
existing configuration. Usage is summed only from measured reports, and a
partially measured metric stays unknown instead of becoming a smaller number.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.services.agent.agent_store import ProviderCallRecord, StoredEvent
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.runtime_adapter import RuntimeConfigSnapshot
from app.services.agent.usage_service import (
    ProviderProfile,
    ProviderProfileRegistry,
    ProfileInvalid,
    ProfileNotConfigured,
    UsageService,
    _token_dicts,
)

START = datetime(2026, 11, 5, 12, 0, 0, tzinfo=UTC)


def profile(**overrides: object) -> ProviderProfile:
    values: dict[str, object] = {
        "profile_id": "magpie-trial",
        "provider": "magpie",
        "model_id": "opencode-go/deepseek-v4.1-flash",
        "base_url": "http://192.168.1.173:3425/v1",
        "protocol": "openai-compatible",
        "api_key_env": "MAGPIE_GATEWAY_KEY",
        "credential_ref": "secret://magpie/gateway",
        "max_output_tokens": 4096,
        "timeout_seconds": 600,
    }
    values.update(overrides)
    return ProviderProfile(**values)  # type: ignore[arg-type]


def snapshot(**overrides: object) -> RuntimeConfigSnapshot:
    values: dict[str, object] = {
        "provider_profile_id": "magpie-trial",
        "provider": "magpie",
        "model_id": "opencode-go/deepseek-v4.1-flash",
        "base_url": "http://192.168.1.173:3425/v1",
        "credential_ref": "secret://magpie/gateway",
        "max_output_tokens": 4096,
    }
    values.update(overrides)
    return RuntimeConfigSnapshot(**values)  # type: ignore[arg-type]


def usage_event(payload: dict[str, object], *, run_id: str = "run-1", seq: int = 1) -> StoredEvent:
    return StoredEvent(
        run_id=run_id, seq=seq, type="usage", timestamp=START, payload=payload
    )


# ---------------------------------------------------------------------------
# ProviderProfile
# ---------------------------------------------------------------------------


def test_profile_records_the_env_name_and_never_a_value() -> None:
    view = profile().public_view()

    assert view["apiKeyEnv"] == "MAGPIE_GATEWAY_KEY"
    assert view["provider"] == "magpie"
    assert view["modelId"] == "opencode-go/deepseek-v4.1-flash"
    assert view["baseUrl"] == "http://192.168.1.173:3425/v1"
    assert view["hasCredentialRef"] is True
    # No field carries the credential itself.
    assert "apiKey" not in view
    assert "key" not in {name.lower() for name in view}


@pytest.mark.parametrize(
    "bad",
    [
        "sk-live-abcdef123456",  # looks like a value, not a name
        "MAGPIE-KEY-WITH-DASHES",
        "with spaces",
        "",
    ],
)
def test_api_key_env_must_be_an_environment_variable_name(bad: str) -> None:
    with pytest.raises(ProfileInvalid):
        profile(api_key_env=bad).validate()


def test_credential_ref_must_be_a_reference_not_a_value() -> None:
    with pytest.raises(ProfileInvalid):
        profile(credential_ref="api_key=sk-live-abcdef123456").validate()


def test_registering_a_provider_never_overwrites_an_existing_one() -> None:
    registry = ProviderProfileRegistry()
    first = registry.register(profile())

    second = registry.register(
        profile(model_id="opencode-go/kimi-k3", base_url="http://other:1/v1")
    )

    assert first.created is True
    assert second.created is False
    assert second.replaced is False
    # The existing configuration is untouched: model, endpoint and env name.
    stored = registry.get("magpie-trial")
    assert stored.model_id == "opencode-go/deepseek-v4.1-flash"
    assert stored.base_url == "http://192.168.1.173:3425/v1"
    assert stored.api_key_env == "MAGPIE_GATEWAY_KEY"


def test_replace_is_explicit() -> None:
    registry = ProviderProfileRegistry([profile()])

    result = registry.register(profile(model_id="opencode-go/glm-5.3"), replace=True)

    assert result.replaced is True
    assert registry.get("magpie-trial").model_id == "opencode-go/glm-5.3"


def test_unknown_profile_reports_model_not_configured() -> None:
    registry = ProviderProfileRegistry()
    with pytest.raises(ProfileNotConfigured) as excinfo:
        registry.get("nope")
    assert excinfo.value.code == "MODEL_NOT_CONFIGURED"


# ---------------------------------------------------------------------------
# Usage from run events
# ---------------------------------------------------------------------------


def test_usage_reports_are_read_from_events_with_wire_and_snake_case() -> None:
    reports = _token_dicts(
        [
            usage_event({"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}),
            usage_event({"promptTokens": 5, "completionTokens": 1, "totalTokens": 6}, seq=2),
            usage_event({"usage": {"input_tokens": 3, "output_tokens": 1}}, seq=3),
        ]
    )
    assert reports == [
        {"prompt": 10, "completion": 2, "total": 12},
        {"prompt": 5, "completion": 1, "total": 6},
        {"prompt": 3, "completion": 1},
    ]


def test_record_from_run_sums_measured_values_and_keeps_the_model() -> None:
    store = MemoryAgentStore()
    service = UsageService(store, clock=lambda: START)
    events = [
        usage_event({"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}),
        usage_event({"prompt_tokens": 4, "completion_tokens": 1, "total_tokens": 5}, seq=2),
        StoredEvent(run_id="run-1", seq=3, type="text_delta", timestamp=START, payload={"text": "x"}),
    ]

    record = service.record_from_run(
        run_id="run-1",
        config=snapshot(),
        events=events,
        started_at=START,
        ended_at=START + timedelta(milliseconds=1500),
        status="completed",
    )

    assert record.provider == "magpie"
    assert record.model_id == "opencode-go/deepseek-v4.1-flash"
    assert (record.prompt_tokens, record.completion_tokens, record.total_tokens) == (14, 3, 17)
    assert record.usage_source == "provider"
    assert record.status == "completed"
    assert record.ended_at - record.started_at == timedelta(milliseconds=1500)
    # No price entry was configured, so no cost is invented.
    assert record.cost_estimate is None


def test_missing_usage_stays_unknown() -> None:
    service = UsageService(MemoryAgentStore(), clock=lambda: START)

    record = service.record_from_run(
        run_id="run-1",
        config=snapshot(),
        events=[
            StoredEvent(run_id="run-1", seq=1, type="text_delta", timestamp=START, payload={"text": "x"})
        ],
        started_at=START,
        ended_at=START,
        status="completed",
    )

    assert record.usage_source == "unknown"
    assert record.prompt_tokens is None
    assert record.completion_tokens is None
    assert record.total_tokens is None


def test_a_metric_missing_from_one_report_is_not_partially_summed() -> None:
    service = UsageService(MemoryAgentStore(), clock=lambda: START)
    events = [
        usage_event({"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}),
        usage_event({"total_tokens": 5}, seq=2),
    ]

    record = service.record_from_run(
        run_id="run-1",
        config=snapshot(),
        events=events,
        started_at=START,
        ended_at=START,
        status="completed",
    )

    # prompt/completion were not reported by the second call: unknown, not 10/2.
    assert record.prompt_tokens is None
    assert record.completion_tokens is None
    # total was measured by both, so it is a real sum.
    assert record.total_tokens == 17
    assert record.usage_source == "provider"


def test_no_configuration_means_unknown_provider_not_a_guess() -> None:
    service = UsageService(MemoryAgentStore(), clock=lambda: START)
    record = service.record_from_run(
        run_id="run-1",
        config=None,
        events=[usage_event({"total_tokens": 3})],
        started_at=START,
        ended_at=START,
        status="interrupted",
    )
    assert record.provider == "unknown"
    assert record.model_id == "unknown"
    assert record.total_tokens == 3


# ---------------------------------------------------------------------------
# Pagination and summary
# ---------------------------------------------------------------------------


def _seed_calls(store: MemoryAgentStore, count: int) -> None:
    records = [
        ProviderCallRecord(
            id=f"call-{index:02d}",
            run_id="run-1",
            provider_profile_id="magpie-trial",
            provider="magpie",
            model_id="opencode-go/deepseek-v4.1-flash",
            started_at=START + timedelta(seconds=index),
            ended_at=START + timedelta(seconds=index, milliseconds=250),
            status="completed",
            prompt_tokens=None if index == 2 else 5,
            completion_tokens=None if index == 2 else 3,
            total_tokens=None if index == 2 else 8,
            usage_source="unknown" if index == 2 else "provider",
            cost_estimate=None,
            cost_currency=None,
            price_version=None,
        )
        for index in range(count)
    ]
    for record in records:
        store.record_provider_call(record)


def test_page_walks_the_run_in_stable_keyset_order() -> None:
    store = MemoryAgentStore()
    _seed_calls(store, 5)
    service = UsageService(store)

    first = service.page("run-1", limit=2)
    assert [call.id for call in first.calls] == ["call-00", "call-01"]
    assert first.has_more is True
    assert first.next_cursor

    second = service.page("run-1", cursor=first.next_cursor, limit=2)
    assert [call.id for call in second.calls] == ["call-02", "call-03"]
    assert second.has_more is True

    third = service.page("run-1", cursor=second.next_cursor, limit=2)
    assert [call.id for call in third.calls] == ["call-04"]
    assert third.has_more is False
    assert third.next_cursor is None


def test_page_cursor_is_clamped_and_stale_cursors_yield_an_empty_page() -> None:
    store = MemoryAgentStore()
    _seed_calls(store, 3)
    service = UsageService(store)

    clamped = service.page("run-1", limit=10_000)
    assert len(clamped.calls) == 3
    assert clamped.has_more is False

    # A cursor past the end yields nothing rather than silently restarting.
    stale = service.page("run-1", cursor="2999-01-01T00:00:00+00:00|zzz")
    assert stale.calls == ()
    assert stale.has_more is False


def test_wire_shape_marks_unknown_as_null_and_computes_duration() -> None:
    store = MemoryAgentStore()
    _seed_calls(store, 3)
    service = UsageService(store)

    page = service.page("run-1", limit=3).to_wire()

    third = page["calls"][2]
    assert third["promptTokens"] is None
    assert third["totalTokens"] is None
    assert third["usageSource"] == "unknown"
    assert third["durationMs"] == 250
    assert third["modelId"] == "opencode-go/deepseek-v4.1-flash"


def test_summary_reports_partial_measurement_as_unknown() -> None:
    store = MemoryAgentStore()
    _seed_calls(store, 3)
    service = UsageService(store)

    summary = service.summary("run-1")

    assert summary["calls"] == 3
    assert summary["partial"] is True
    # A partial measurement must not be presented as a total.
    assert summary["promptTokens"] is None
    assert summary["totalTokens"] is None
    assert summary["usageSource"] == "provider"


def test_summary_without_any_measurement_is_unknown() -> None:
    store = MemoryAgentStore()
    store.record_provider_call(
        ProviderCallRecord(
            id="call-x",
            run_id="run-1",
            provider_profile_id="magpie-trial",
            provider="magpie",
            model_id="opencode-go/deepseek-v4.1-flash",
            started_at=START,
            ended_at=START,
            status="failed",
            prompt_tokens=None,
            completion_tokens=None,
            total_tokens=None,
            usage_source="unknown",
            cost_estimate=None,
            cost_currency=None,
            price_version=None,
        )
    )
    summary = UsageService(store).summary("run-1")

    assert summary["usageSource"] == "unknown"
    assert summary["promptTokens"] is None
    assert summary["cost"] is None
