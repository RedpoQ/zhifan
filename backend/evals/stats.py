"""Pure standard-library statistics for paired evaluation runs."""

from __future__ import annotations

import math
import random
from statistics import NormalDist
from typing import Sequence


def wilson_interval(successes: int, trials: int, confidence: float = 0.95) -> tuple[float, float] | None:
    """Return a two-sided Wilson score interval, or ``None`` when n is zero."""
    if isinstance(successes, bool) or isinstance(trials, bool):
        raise ValueError("successes and trials must be integers")
    if not isinstance(successes, int) or not isinstance(trials, int):
        raise ValueError("successes and trials must be integers")
    if trials < 0 or successes < 0 or successes > trials:
        raise ValueError("require 0 <= successes <= trials")
    if not 0 < confidence < 1:
        raise ValueError("confidence must be between 0 and 1")
    if trials == 0:
        return None

    z = NormalDist().inv_cdf((1 + confidence) / 2)
    proportion = successes / trials
    z_squared = z * z
    denominator = 1 + z_squared / trials
    center = (proportion + z_squared / (2 * trials)) / denominator
    margin = z * ((proportion * (1 - proportion) / trials
                   + z_squared / (4 * trials * trials)) ** 0.5) / denominator
    # The interval is a probability, so clamp the floating-point residue: with
    # x == n the upper bound evaluates to 1 + 1e-16 and with x == 0 the lower
    # bound evaluates to -1e-17. Reporting those as-is leaks noise into output.
    return max(0.0, center - margin), min(1.0, center + margin)


def mcnemar_test(a_only_correct: int, b_only_correct: int) -> dict[str, float | int | str | bool]:
    """McNemar statistic and exact two-sided binomial p-value.

    ``a_only_correct`` counts pairs where only A is correct; ``b_only_correct``
    counts pairs where only B is correct. The exact p-value is used at every n.
    """
    if (isinstance(a_only_correct, bool) or isinstance(b_only_correct, bool)
            or not isinstance(a_only_correct, int) or not isinstance(b_only_correct, int)
            or a_only_correct < 0 or b_only_correct < 0):
        raise ValueError("discordant counts must be non-negative integers")
    discordant = a_only_correct + b_only_correct
    statistic = ((a_only_correct - b_only_correct) ** 2 / discordant) if discordant else 0.0
    if discordant:
        lower_tail = sum(
            math.comb(discordant, k) for k in range(min(a_only_correct, b_only_correct) + 1)
        ) / (2 ** discordant)
        p_value = min(1.0, 2 * lower_tail)
    else:
        p_value = 1.0
    if a_only_correct > b_only_correct:
        direction = "A"
    elif b_only_correct > a_only_correct:
        direction = "B"
    else:
        direction = "tie"
    return {"a_only_correct": a_only_correct, "b_only_correct": b_only_correct,
            "discordant": discordant, "statistic": statistic,
            "p_value": p_value, "direction": direction}


def bootstrap_difference(
    paired_correct: Sequence[tuple[bool, bool]],
    *,
    confidence: float = 0.95,
    resamples: int = 10_000,
    seed: int = 20261119,
) -> tuple[float, float] | None:
    """Percentile bootstrap CI for paired correct-rate difference (A minus B)."""
    if not 0 < confidence < 1:
        raise ValueError("confidence must be between 0 and 1")
    if isinstance(resamples, bool) or not isinstance(resamples, int) or resamples <= 0:
        raise ValueError("resamples must be a positive integer")
    if any(not isinstance(a, bool) or not isinstance(b, bool) for a, b in paired_correct):
        raise ValueError("paired outcomes must be booleans")
    if not paired_correct:
        return None

    differences = [int(a) - int(b) for a, b in paired_correct]
    generator = random.Random(seed)
    estimates = sorted(
        sum(differences[generator.randrange(len(differences))] for _ in differences)
        / len(differences)
        for _ in range(resamples)
    )
    tail = (1 - confidence) / 2
    lower_position = tail * (len(estimates) - 1)
    lower_index = int(lower_position)
    lower_fraction = lower_position - lower_index
    lower = (estimates[lower_index] * (1 - lower_fraction)
             + estimates[min(lower_index + 1, len(estimates) - 1)] * lower_fraction)
    upper_position = (1 - tail) * (len(estimates) - 1)
    upper_index = int(upper_position)
    upper_fraction = upper_position - upper_index
    upper = (estimates[upper_index] * (1 - upper_fraction)
             + estimates[min(upper_index + 1, len(estimates) - 1)] * upper_fraction)
    return lower, upper


__all__ = ["bootstrap_difference", "mcnemar_test", "wilson_interval"]
