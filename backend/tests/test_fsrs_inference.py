from dataclasses import replace
import math

import pytest

from app.services.fsrs_inference import (
    FSRS7_PARAMETERS,
    MODEL_VERSION,
    MemoryState,
    ParameterSet,
    next_states,
)


# Each row is one rating result from the official new-card example. The source
# explicitly supplies None state, 0 elapsed days, and desired retention 0.9.
# These are the only direct next_states output values found in the reference.
OFFICIAL_NEW_CARD_VECTORS = [
    pytest.param(
        "again", 0.1104, 6.1686, 0.08832, 3.8275626e-5,
        id="official-new-again",
    ),
    pytest.param(
        "hard", 2.2395, 5.261278, 1.7916001, 0.5974598,
        id="official-new-hard",
    ),
    pytest.param(
        "good", 3.9221, 3.5307243, 3.13768, 4.7777247,
        id="official-new-good",
    ),
    pytest.param(
        "easy", 11.7841, 1.0, 9.427279, 53.869392,
        id="official-new-easy",
    ),
]


@pytest.mark.parametrize("rating,stability,difficulty,fast,interval", OFFICIAL_NEW_CARD_VECTORS)
def test_official_fsrs7_new_card_vectors(rating, stability, difficulty, fast, interval):
    """Reference: fsrs-src/src/inference.rs:388-403 (four rating outputs)."""
    actual = getattr(next_states(None, 0.0, 0.9), rating)
    assert actual.memory.stability == pytest.approx(stability, rel=2e-5, abs=1e-7)
    assert actual.memory.difficulty == pytest.approx(difficulty, rel=2e-5, abs=1e-7)
    assert actual.memory.stability_fast == pytest.approx(fast, rel=2e-5, abs=1e-7)
    assert actual.interval_days == pytest.approx(interval, rel=2e-4, abs=1e-7)


def test_default_parameters_are_frozen_and_hash_checked():
    assert len(FSRS7_PARAMETERS.values) == 34
    stale = replace(FSRS7_PARAMETERS, sha256="0" * 64)
    with pytest.raises(ValueError, match="hash mismatch"):
        next_states(None, 0.0, 0.9, parameter_set=stale)


def test_parameter_vector_rejects_wrong_length_nan_and_negative_values():
    with pytest.raises(ValueError, match="exactly 34"):
        next_states(None, 0.0, 0.9, parameter_set=ParameterSet.from_values((1.0,)))
    for index, bad_value in ((4, math.nan), (4, -1.0)):
        values = list(FSRS7_PARAMETERS.values)
        values[index] = bad_value
        params = ParameterSet.from_values(tuple(values))
        with pytest.raises(ValueError, match="finite and non-negative"):
            next_states(None, 0.0, 0.9, parameter_set=params)


def test_model_version_and_elapsed_precision_contract():
    with pytest.raises(ValueError, match="unsupported model version"):
        next_states(None, 0.0, 0.9, model_version="FSRS-6")
    fractional = next_states(None, 0.375, 0.9)
    zero = next_states(None, 0.0, 0.9)
    assert fractional == zero  # Initial review does not consume elapsed time.


def test_existing_state_zero_and_fractional_elapsed_are_valid():
    state = MemoryState(10.0, 5.0, 8.0)
    at_zero = next_states(state, 0.0, 0.9)
    fractional = next_states(state, 0.25, 0.9)
    assert at_zero != fractional
    assert all(math.isfinite(item.interval_days) for item in (at_zero.again, at_zero.hard, at_zero.good, at_zero.easy))


@pytest.mark.parametrize("elapsed", [-0.1, math.nan, math.inf])
def test_invalid_elapsed_is_rejected(elapsed):
    with pytest.raises(ValueError, match="days_elapsed"):
        next_states(None, elapsed, 0.9)


@pytest.mark.parametrize("retention", [0.69, 0.991, math.nan])
def test_retention_outside_supported_bounds_is_rejected(retention):
    with pytest.raises(ValueError, match="desired_retention"):
        next_states(None, 0.0, retention)


@pytest.mark.parametrize("retention", [0.7, 0.99])
def test_retention_boundaries_are_supported(retention):
    result = next_states(None, 0.0, retention)
    assert all(0.0 <= item.interval_days <= 36500.0 for item in (result.again, result.hard, result.good, result.easy))


def test_extreme_elapsed_is_finite():
    result = next_states(MemoryState(10.0, 5.0, 8.0), 36500.0, 0.9)
    assert all(math.isfinite(item.interval_days) for item in (result.again, result.hard, result.good, result.easy))


def test_missing_fast_stability_is_rejected_for_fsrs7():
    with pytest.raises((TypeError, ValueError)):
        next_states(MemoryState(10.0, 5.0, None), 1.0, 0.9)


def test_repeated_calls_are_identical():
    arguments = (MemoryState(8.5, 4.2, 6.8), 3.75, 0.87)
    assert next_states(*arguments) == next_states(*arguments)
    assert MODEL_VERSION == "FSRS-7"
