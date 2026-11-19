"""Pure normalization and aggregation for the offline evaluation harness."""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable, Mapping

BUCKETS = ("correct", "partial", "incorrect", "unknown", "error")
#: The buckets that mean "the answer was judged"; ``unknown``/``error`` sit
#: outside every denominator. Every coverage rule reads this, never a slice.
JUDGED_BUCKETS = BUCKETS[:3]
#: Membership test for an ``actual`` value read back from ``results.jsonl``.
KNOWN_BUCKETS = frozenset(BUCKETS)
VERDICT_MAP = {
    "correct": "correct",
    "partial": "partial",
    "wrong": "incorrect",
    "incorrect": "incorrect",
    "unknown": "unknown",
}


def normalize_verdict(verdict: object) -> str:
    """Map a product verdict into an eval bucket; malformed verdicts are errors."""
    if not isinstance(verdict, str):
        return "error"
    return VERDICT_MAP.get(verdict.strip().lower(), "error")


def score_verdict(expected: object, actual: object) -> dict[str, Any]:
    """Return a deterministic row for one hand-labelled grading example."""
    if not isinstance(expected, str) or expected not in BUCKETS[:-1]:
        return {"expected": expected, "actual": "error", "agreement": None,
                "error": "invalid expected verdict"}
    bucket = normalize_verdict(actual)
    return {"expected": expected, "actual": bucket,
            "agreement": expected == bucket if bucket != "error" else None,
            "error": "invalid product verdict" if bucket == "error" else None}


def score_error(error: object) -> dict[str, Any]:
    """Represent an evaluation failure without treating it as a wrong answer."""
    return {"actual": "error", "agreement": None, "error": str(error)}


def summarize(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Aggregate actual verdict buckets. Unknown and error stay separate."""
    materialized = list(rows)
    counts = Counter(row.get("actual") for row in materialized)
    total = len(materialized)
    verdicts = {
        bucket: {"count": counts.get(bucket, 0),
                 "rate": counts.get(bucket, 0) / total if total else 0.0}
        for bucket in BUCKETS
    }
    judged = sum(counts.get(bucket, 0) for bucket in JUDGED_BUCKETS)
    agreements = [row["agreement"] for row in materialized
                  if isinstance(row.get("agreement"), bool)]
    return {
        "sample_count": total,
        "verdicts": verdicts,
        "coverage": judged / total if total else 0.0,
        "agreement_count": sum(agreements),
        "agreement_rate": (sum(agreements) / len(agreements) if agreements else None),
    }


def score_generation_sample(expected_concepts: object, generated_text: object) -> dict[str, Any]:
    """Measure concept mention coverage in generated output with fixed substring matching."""
    if (not isinstance(expected_concepts, list) or not expected_concepts
            or any(not isinstance(item, str) or not item.strip() for item in expected_concepts)):
        return score_error("missing or invalid expected_concepts")
    if not isinstance(generated_text, str):
        return score_error("generated output is not text")
    normalized_output = generated_text.casefold()
    matched = [concept for concept in expected_concepts
               if concept.casefold() in normalized_output]
    ratio = len(matched) / len(expected_concepts)
    actual = ("correct" if ratio == 1 else "partial" if ratio > 0 else "incorrect")
    return {"actual": actual, "matched_concepts": matched,
            "missing_concepts": [item for item in expected_concepts if item not in matched],
            "concept_coverage": ratio, "agreement": None, "error": None}
