"""Offline FSRS-7 inference with frozen parameters and explicit versioning.

Elapsed precision follows FSRS-7: ``days_elapsed`` is a finite float and
fractional days are retained (no rounding to whole days). This module performs
no I/O and reads no clock.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Final

MODEL_VERSION: Final = "FSRS-7"
_PARAMETER_VALUES: Final[tuple[float, ...]] = (
    0.1104, 2.2395, 3.9221, 11.7841, 6.1686, 0.6457, 3.6807, 1.9795, 0.0,
    1.3826, 0.7024, 0.5999, 0.8146, 0.6398, 1.0, 1.3207, 0.6707, 3.8668,
    0.4416, 0.0934, 1.8631, 0.6162, 1.0869, 0.1567, 0.0801, 0.2421,
    0.9464, 0.1433, 0.7145, 0.0, 0.5667, 0.3734, 0.5333, 0.3048,
)


def _parameter_digest(values: tuple[float, ...]) -> str:
    payload = json.dumps(values, separators=(",", ":"), allow_nan=True).encode("ascii")
    return hashlib.sha256(payload).hexdigest()


@dataclass(frozen=True)
class ParameterSet:
    """An immutable FSRS parameter vector and its SHA-256 content hash."""

    values: tuple[float, ...]
    sha256: str

    @classmethod
    def from_values(cls, values: tuple[float, ...]) -> "ParameterSet":
        frozen = tuple(values)
        return cls(frozen, _parameter_digest(frozen))


FSRS7_PARAMETERS: Final = ParameterSet.from_values(_PARAMETER_VALUES)


@dataclass(frozen=True)
class MemoryState:
    """FSRS-7 state after a review; new cards are represented by ``None``."""

    stability: float
    difficulty: float
    stability_fast: float


@dataclass(frozen=True)
class ItemState:
    memory: MemoryState
    interval_days: float


@dataclass(frozen=True)
class NextStates:
    again: ItemState
    hard: ItemState
    good: ItemState
    easy: ItemState


def _validate_parameters(parameter_set: ParameterSet) -> None:
    if len(parameter_set.values) != 34:
        raise ValueError("FSRS-7 requires exactly 34 parameters")
    if any(not math.isfinite(value) or value < 0 for value in parameter_set.values):
        raise ValueError("parameters must be finite and non-negative")
    if parameter_set.sha256 != _parameter_digest(parameter_set.values):
        raise ValueError("parameter hash mismatch")
    if not 0.0 < parameter_set.values[25] or not 0.0 < parameter_set.values[26]:
        raise ValueError("retention parameters must be positive")


def _validate_state(state: MemoryState) -> None:
    if not all(math.isfinite(value) for value in (state.stability, state.difficulty, state.stability_fast)):
        raise ValueError("memory state values must be finite")
    if state.stability <= 0 or state.stability_fast <= 0 or not 1 <= state.difficulty <= 10:
        raise ValueError("memory state is outside FSRS-7 bounds")


def _retention(w: tuple[float, ...], t: float, state: MemoryState) -> float:
    s = min(36500.0, max(0.0001, state.stability))
    sf = min(36500.0, max(0.0001, state.stability_fast))
    d = min(10.0, max(1.0, state.difficulty))
    elapsed = max(0.0, t)

    decay_fast = min(0.95, max(0.01, w[23] * sf ** (w[33] - 0.3)))
    factor_fast = math.exp(min(60.0, math.log(w[25]) / -decay_fast)) - 1.0
    r_fast = (1.0 + elapsed / sf * factor_fast) ** -decay_fast

    decay_slow = min(0.95, max(0.01, w[24]))
    factor_slow = w[26] ** (-1.0 / decay_slow) - 1.0
    difficulty_scale = math.exp((d - 5.0) * (w[32] - 0.3))
    r_slow = (1.0 + factor_slow * difficulty_scale * elapsed / s) ** -decay_slow

    weight_fast = w[27] * sf ** -w[29]
    weight_slow = w[28] * s**w[30] * math.exp((d - 5.0) * (w[31] - 0.5))
    mixed = (weight_fast * r_fast + weight_slow * r_slow) / (weight_fast + weight_slow)
    return mixed * (1.0 - 2e-5) + 1e-5


def _stability_for_set(
    w: tuple[float, ...], old_s: float, difficulty: float, recall: float, rating: int, start: int
) -> float:
    hard_penalty = w[start + 6] if rating == 2 else 1.0
    easy_bonus = w[start + 7] if rating == 4 else 1.0
    failed_s = w[start + 3] * ((old_s + 1.0) ** w[start + 4] - 1.0) * math.exp((1.0 - recall) * w[start + 5])
    limited = min(old_s, failed_s)
    if rating == 1:
        return min(36500.0, max(0.0001, limited))
    growth = (
        math.exp(w[start] - 1.5)
        * (11.0 - difficulty)
        * old_s ** (-w[start + 1])
        * (math.exp((1.0 - recall) * w[start + 2]) - 1.0)
        * hard_penalty
        * easy_bonus
        + 1.0
    )
    return min(36500.0, max(0.0001, max(limited, old_s * growth)))


def _next_interval(w: tuple[float, ...], state: MemoryState, desired_retention: float) -> float:
    # Monotone inversion of the official FSRS-7 forgetting curve.
    low, high = 0.0, min(36500.0, max(state.stability, state.stability_fast, 1.0))
    while _retention(w, high, state) > desired_retention and high < 36500.0:
        high = min(36500.0, high * 2.0)
    for _ in range(80):
        mid = (low + high) / 2.0
        if _retention(w, mid, state) > desired_retention:
            low = mid
        else:
            high = mid
    return (low + high) / 2.0


def next_states(
    state: MemoryState | None,
    days_elapsed: float,
    desired_retention: float,
    *,
    model_version: str = MODEL_VERSION,
    parameter_set: ParameterSet = FSRS7_PARAMETERS,
) -> NextStates:
    """Return four possible post-review states without side effects.

    ``model_version`` and the immutable parameter vector/hash are validated on
    every call. ``days_elapsed`` preserves fractional day precision as FSRS-7
    does; elapsed time is never rounded. Missing ``stability_fast`` is invalid
    for FSRS-7 because the fast trace is part of this model's state.
    """
    if model_version != MODEL_VERSION:
        raise ValueError(f"unsupported model version: {model_version!r}")
    _validate_parameters(parameter_set)
    if not math.isfinite(days_elapsed) or days_elapsed < 0:
        raise ValueError("days_elapsed must be finite and non-negative")
    if not math.isfinite(desired_retention) or not 0.7 <= desired_retention <= 0.99:
        raise ValueError("desired_retention must be between 0.7 and 0.99")
    if state is not None:
        _validate_state(state)

    w = parameter_set.values
    new_card = state is None
    source = state or MemoryState(0.0, 0.0, 0.0)
    result: list[ItemState] = []
    for rating in range(1, 5):
        if new_card:
            stability = w[rating - 1]
            memory = MemoryState(
                stability,
                min(10.0, max(1.0, w[4] - math.exp(w[5] * (rating - 1)) + 1.0)),
                stability * 0.8,
            )
        else:
            old_s = min(36500.0, max(0.0001, source.stability))
            old_sf = min(36500.0, max(0.0001, source.stability_fast))
            old_d = min(10.0, max(1.0, source.difficulty))
            recall = _retention(w, days_elapsed, MemoryState(old_s, old_d, old_sf))
            stability = _stability_for_set(w, old_s, old_d, recall, rating, 7)
            fast_recall = _fast_recall(w, days_elapsed, old_sf)
            fast_stability = _stability_for_set(w, old_sf, old_d, fast_recall, rating, 15)
            if rating == 1:
                fast_stability = min(fast_stability, stability * 0.8)
            delta_difficulty = -w[6] * (rating - 3)
            if rating == 1:
                delta_difficulty *= recall + 0.1
            difficulty = old_d + (10.0 - old_d) * delta_difficulty / 9.0
            initial_difficulty = w[4] - math.exp(w[5] * 3) + 1.0
            difficulty = min(10.0, max(1.0, initial_difficulty * 0.01 + difficulty * 0.99))
            memory = MemoryState(stability, difficulty, fast_stability)
        result.append(ItemState(memory, _next_interval(w, memory, desired_retention)))
    return NextStates(*result)


def _fast_recall(w: tuple[float, ...], elapsed: float, stability_fast: float) -> float:
    sf = min(36500.0, max(0.0001, stability_fast))
    decay = min(0.95, max(0.01, w[23] * sf ** (w[33] - 0.3)))
    factor = math.exp(min(60.0, math.log(w[25]) / -decay)) - 1.0
    return (1.0 + max(0.0, elapsed) / sf * factor) ** -decay
