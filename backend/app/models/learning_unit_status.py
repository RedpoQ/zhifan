"""Persisted learning-unit statuses that hide a unit from current views."""

UNIT_STATUS_HIDDEN = "hidden"
UNIT_STATUS_MERGED = "merged"
HIDDEN_UNIT_STATUSES = frozenset({UNIT_STATUS_HIDDEN, UNIT_STATUS_MERGED})
