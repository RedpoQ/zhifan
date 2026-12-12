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
        run_state="completed",
    )

    assert record.provider == "magpie"
    assert record.model_id == "opencode-go/deepseek-v4.1-flash"
    assert (record.prompt_tokens, record.completion_tokens, record.total_tokens) == (14, 3, 17)
    assert record.usage_source == "provider"
    # The row's status is the provider-call outcome, not the run state.
    assert record.status == "ok"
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
        run_state="completed",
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
        run_state="completed",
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
        run_state="interrupted",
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
            status="ok",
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
            status="error",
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


# ---------------------------------------------------------------------------
# Aggregation by day / by model
# ---------------------------------------------------------------------------


def _call(
    call_id: str,
    *,
    started_at: datetime,
    prompt: int | None,
    completion: int | None,
    total: int | None,
    cost: float | None = None,
    currency: str | None = None,
    model_id: str = "opencode-go/deepseek-v4.1-flash",
    provider_id: str = "magpie-trial",
) -> ProviderCallRecord:
    return ProviderCallRecord(
        id=call_id,
        run_id="run-1",
        provider_profile_id=provider_id,
        provider="magpie",
        model_id=model_id,
        started_at=started_at,
        ended_at=started_at,
        status="ok",
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=total,
        usage_source="unknown" if prompt is None else "provider",
        cost_estimate=cost,
        cost_currency=currency,
        price_version="v1" if cost is not None else None,
    )


def test_the_daily_report_groups_in_utc_and_keeps_unknown_separate() -> None:
    store = MemoryAgentStore()
    store.record_provider_call(
        _call("a", started_at=START.replace(day=5), prompt=100, completion=10, total=110)
    )
    store.record_provider_call(
        _call("b", started_at=START.replace(day=5, hour=23), prompt=None, completion=None, total=None)
    )
    store.record_provider_call(
        _call(
            "c",
            started_at=START.replace(day=6),
            prompt=200,
            completion=20,
            total=220,
            cost=0.001,
            currency="USD",
        )
    )
    service = UsageService(store)

    report = service.report(since=START.replace(day=1), until=START.replace(day=10))

    assert report["groupBy"] == "day"
    by_day = {bucket["day"]: bucket for bucket in report["buckets"]}
    assert set(by_day) == {"2026-11-05", "2026-11-06"}

    mixed = by_day["2026-11-05"]
    # One call was never measured, so the day's totals are unknown — not 100/10.
    assert (mixed["calls"], mixed["measuredCalls"], mixed["unknownCalls"]) == (2, 1, 1)
    assert mixed["promptTokens"] is None
    assert mixed["totalTokens"] is None
    assert mixed["partial"] is True
    # No price on the measured call: cost unknown, and the counts say why.
    assert mixed["cost"] is None
    assert (mixed["pricedCalls"], mixed["unpricedCalls"]) == (0, 1)

    priced = by_day["2026-11-06"]
    assert priced["totalTokens"] == 220
    assert priced["cost"] == 0.001
    assert priced["costCurrency"] == "USD"
    assert priced["costSource"] == "estimated"
    # The envelope totals the whole window on the same rules.
    assert report["totals"]["calls"] == 3
    assert report["totals"]["totalTokens"] is None


def test_a_real_zero_cost_is_not_confused_with_an_unpriced_call() -> None:
    store = MemoryAgentStore()
    store.record_provider_call(
        _call(
            "free",
            started_at=START,
            prompt=10,
            completion=5,
            total=15,
            cost=0.0,
            currency="USD",
        )
    )
    service = UsageService(store)

    report = service.report(since=START.replace(day=1), until=START.replace(day=10))

    (bucket,) = report["buckets"]
    assert bucket["pricedCalls"] == 1
    assert bucket["unpricedCalls"] == 0
    assert bucket["cost"] == 0.0
    assert bucket["costSource"] == "estimated"


def test_the_model_report_groups_by_provider_and_model() -> None:
    store = MemoryAgentStore()
    store.record_provider_call(
        _call("a", started_at=START, prompt=10, completion=1, total=11)
    )
    store.record_provider_call(
        _call(
            "b",
            started_at=START,
            prompt=20,
            completion=2,
            total=22,
            model_id="opencode-go/kimi-k3",
        )
    )
    store.record_provider_call(
        _call(
            "c",
            started_at=START,
            prompt=30,
            completion=3,
            total=33,
            provider_id="other-provider",
        )
    )
    service = UsageService(store)

    report = service.report(
        since=START.replace(day=1), until=START.replace(day=10), group_by="model"
    )

    keys = {
        (bucket["providerProfileId"], bucket["modelId"]) for bucket in report["buckets"]
    }
    assert keys == {
        ("magpie-trial", "opencode-go/deepseek-v4.1-flash"),
        ("magpie-trial", "opencode-go/kimi-k3"),
        ("other-provider", "opencode-go/deepseek-v4.1-flash"),
    }
    assert report["totals"]["calls"] == 3


def test_the_report_window_is_exclusive_at_the_end_and_validated() -> None:
    store = MemoryAgentStore()
    store.record_provider_call(
        _call("a", started_at=START, prompt=1, completion=1, total=2)
    )
    service = UsageService(store)

    assert service.report(since=START, until=START)["buckets"] == []
    assert len(service.report(since=START, until=START + timedelta(days=1))["buckets"]) == 1
    with pytest.raises(ValueError):
        service.report(since=START, until=START, group_by="hour")


def test_costs_in_different_currencies_are_not_added_together() -> None:
    """1 USD + 1 CNY is not 2 of anything, so no single amount is reported."""

    store = MemoryAgentStore()
    store.record_provider_call(
        _call("usd", started_at=START, prompt=10, completion=5, total=15, cost=0.01, currency="USD")
    )
    store.record_provider_call(
        _call("cny", started_at=START, prompt=20, completion=5, total=25, cost=0.20, currency="CNY")
    )
    service = UsageService(store)

    report = service.report(since=START.replace(day=1), until=START.replace(day=10))

    (bucket,) = report["buckets"]
    assert bucket["measuredCalls"] == 2
    assert bucket["pricedCalls"] == 2
    assert bucket["unpricedCalls"] == 0
    # Tokens are still real; only the amount is withheld.
    assert bucket["totalTokens"] == 40
    assert bucket["cost"] is None
    assert bucket["costCurrency"] is None
    assert bucket["costSource"] is None
    assert bucket["priceVersion"] is None
    assert bucket["mixedCurrency"] is True

    # The same rule applies to the per-run summary the details view reads.
    summary = service.summary("run-1")
    assert summary["cost"] is None
    assert summary["mixedCurrency"] is True


def test_a_single_currency_still_reports_the_amount() -> None:
    store = MemoryAgentStore()
    store.record_provider_call(
        _call("a", started_at=START, prompt=10, completion=5, total=15, cost=0.01, currency="USD")
    )
    store.record_provider_call(
        _call("b", started_at=START, prompt=20, completion=5, total=25, cost=0.02, currency="USD")
    )

    report = UsageService(store).report(since=START.replace(day=1), until=START.replace(day=10))

    (bucket,) = report["buckets"]
    assert bucket["mixedCurrency"] is False
    assert bucket["cost"] == pytest.approx(0.03)
    assert bucket["costCurrency"] == "USD"
    assert bucket["costSource"] == "estimated"


def test_one_unpriced_call_keeps_the_amount_unknown_even_in_one_currency() -> None:
    store = MemoryAgentStore()
    store.record_provider_call(
        _call("priced", started_at=START, prompt=10, completion=5, total=15, cost=0.01, currency="USD")
    )
    store.record_provider_call(
        _call("unpriced", started_at=START, prompt=20, completion=5, total=25)
    )

    report = UsageService(store).report(since=START.replace(day=1), until=START.replace(day=10))

    (bucket,) = report["buckets"]
    assert bucket["mixedCurrency"] is False
    assert bucket["cost"] is None
    assert (bucket["pricedCalls"], bucket["unpricedCalls"]) == (1, 1)


def test_a_direct_call_is_recorded_apart_from_runs() -> None:
    """Document Q&A has no run; its row says so instead of faking one."""

    store = MemoryAgentStore()
    service = UsageService(store, clock=lambda: START)

    record = service.record_call(
        run_id=None,
        config=snapshot(),
        usage=None,
        started_at=START,
        status="ok",
        source="document_ask",
    )

    assert record.run_id is None
    assert record.source == "document_ask"
    assert record.status == "ok"
    assert [call.source for call in store.list_provider_calls_between(
        since=START - timedelta(days=1), until=START + timedelta(days=1)
    )] == ["document_ask"]


def test_the_report_leaves_direct_calls_out_unless_asked_for_them() -> None:
    """A run total must not silently grow by a call no run made."""

    store = MemoryAgentStore()
    service = UsageService(store, clock=lambda: START)
    service.record_from_run(
        run_id="run-1",
        config=snapshot(),
        events=[usage_event({"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15})],
        started_at=START,
        ended_at=START,
        run_state="completed",
    )
    service.record_call(
        run_id=None,
        config=snapshot(),
        usage={"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
        started_at=START,
        status="ok",
        source="document_ask",
    )

    runs_only = service.report(since=START - timedelta(days=1), until=START + timedelta(days=1))
    everything = service.report(
        since=START - timedelta(days=1),
        until=START + timedelta(days=1),
        include_non_run=True,
    )

    assert runs_only["includeNonRun"] is False
    assert runs_only["totals"]["totalTokens"] == 15
    assert everything["includeNonRun"] is True
    assert everything["totals"]["totalTokens"] == 25
