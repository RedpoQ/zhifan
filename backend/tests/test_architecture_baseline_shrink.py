"""`assert_no_unexpected` is the only enforcer of "the baseline may only shrink"."""

from __future__ import annotations

import pytest

from tests.architecture_gate_support import Violation, assert_no_unexpected

RULE = "G-test"


def violation(key: str, path: str = "backend/app/example.py", line: int = 7) -> Violation:
    return Violation(rule=RULE, key=key, path=path, line=line, detail="example rule hit")


def test_a_violation_that_is_not_in_the_baseline_fails_with_its_location() -> None:
    with pytest.raises(AssertionError) as failure:
        assert_no_unexpected(RULE, [violation("new-key")], {RULE: {}})

    message = str(failure.value)
    assert "new violations" in message
    assert "backend/app/example.py:7" in message


def test_a_baseline_entry_that_is_no_longer_detected_fails() -> None:
    with pytest.raises(AssertionError) as failure:
        assert_no_unexpected(RULE, [], {RULE: {"gone-key": "was allowed once"}})

    message = str(failure.value)
    assert "no longer detected" in message
    assert "gone-key" in message


def test_a_baseline_entry_that_is_still_detected_passes() -> None:
    assert_no_unexpected(RULE, [violation("known-key")], {RULE: {"known-key": "justified"}})


def test_an_empty_run_against_an_empty_baseline_passes() -> None:
    assert_no_unexpected(RULE, [], {RULE: {}})


def test_another_rule_s_baseline_does_not_allow_this_rule() -> None:
    with pytest.raises(AssertionError) as failure:
        assert_no_unexpected(RULE, [violation("shared-key")], {"G-other": {"shared-key": "justified"}})

    assert "new violations" in str(failure.value)


def test_a_stale_entry_is_reported_even_next_to_a_new_violation() -> None:
    with pytest.raises(AssertionError) as failure:
        assert_no_unexpected(
            RULE,
            [violation("new-key")],
            {RULE: {"gone-key": "was allowed once"}},
        )

    message = str(failure.value)
    assert "new violations" in message
    assert "no longer detected" in message
