"""A page probe has to name which of three failures it saw.

An `absent` selector, a pane stuck at a non-terminal `data-state`, and a probe
that returned nothing at all send a reader to three different places. The driver
used to answer `missing` for all of them and then say "the page has no
[data-testid=...]", which is only true for the first one — that wording sent at
least one investigation to the wrong place. These assertions keep the split, and
keep the strictness: only a terminal `ready` passes, whatever the wording.
"""
from __future__ import annotations

import re
from pathlib import Path

DRIVER = Path(__file__).resolve().parents[2] / "desktop" / "scripts" / "verify-windows.ps1"
TEXT = DRIVER.read_text(encoding="utf-8")


def test_the_explainer_probe_reports_absence_apart_from_loading() -> None:
    """Selector gone, or element present without a terminal state — not one word."""
    probe = 'const e=document.querySelector("[data-testid=workbench-view-status-model]");if(!e)return "absent";return e.getAttribute("data-state")||"pending"'
    assert probe in TEXT


def test_the_thread_page_probe_reports_absence_apart_from_loading() -> None:
    probe = 'const page=document.querySelector("[data-testid=thread-task-overview]");if(!page)return "absent"'
    assert probe in TEXT


def test_the_fixture_title_has_one_source() -> None:
    """A second copy of the title would wait forever for text nobody sends.

    The no-material journey creates its thread with a literal title and the page probe
    waits for that same title to be painted. Two copies of the string drift silently:
    the check reports a page stuck in ``pending``, which points the reader at the
    product instead of at the fixture.
    """
    assert TEXT.count("导数的含义") == 1, (
        "the fixture title is written more than once; the probe must read $threadTitle"
    )
    assert "t.includes(\"__THREAD_TITLE__\")?\"ready\":\"pending\"" in TEXT, (
        "the title gate must stay a decision: returning ready on either branch makes "
        "pending unreachable and the split pointless"
    )
    assert "$paneProbe.Replace('__THREAD_TITLE__', $threadTitle)" in TEXT


def test_a_stuck_pane_says_which_state_it_is_stuck_in() -> None:
    """The failed check's detail carries the state, the wait and the cause.

    The wording only counts where it is printed. A ``pending`` branch whose text is
    never consumed proves nothing, so this pins the detail of the call that now
    reports a stuck pane.
    """
    assert "state=[$($paneState)] waited=$($paneWaited)s cause=[$paneCause]" in TEXT


def test_only_a_terminal_state_can_pass() -> None:
    """Splitting the wording must not widen what counts as success.

    Each probe's own condition is pinned: a shared "($paneState -eq 'ready')" is
    satisfied by whichever line happens to carry it, so one probe could be relaxed
    to accept ``pending`` while this test stayed green.
    """
    assert "Add-Check 'explainer-renders-in-page' ($paneState -eq 'ready')" in TEXT
    assert (
        "Add-Check 'no-material-thread-page-renders' `\n      ($paneState -eq 'ready') `" in TEXT
    )


def test_a_stuck_explainer_pane_fails_the_check_instead_of_disappearing() -> None:
    """Only an absent element is a lane gap; a pane that never settles is a failure.

    Reporting a stuck pane as ``BLOCKED`` reads as "this lane could not run" and is
    invisible to anyone scanning ``checks.json`` for failures.
    """
    assert re.search(
        r"if \(\$paneState -eq 'absent'\) \{\s*Add-Blocked 'explainer-renders-in-page'", TEXT
    ), "the Blocked branch must be limited to an element that is not there"
    assert TEXT.count("Add-Blocked 'explainer-renders-in-page'") == 1, (
        "a second Blocked call (an elseif on pending, say) would put a product hang back "
        "into the lane-gap bucket while both searches above still match"
    )
    assert re.search(r"Add-Check 'explainer-renders-in-page' \(\$paneState -eq 'ready'\)", TEXT)


def test_each_probe_state_comes_straight_from_the_page() -> None:
    """A normalising step between the page and the decision would fake a terminal state.

    Pinning the comparison alone leaves the assignment free: appending
    ``-replace 'pending','ready'`` to it makes a stuck probe pass while every other
    assertion here stays green.
    """
    lines = TEXT.splitlines()
    initialisers = [line for line in lines if line.strip() == "$paneState = 'absent'"]
    assignments = [line for line in lines if line.lstrip().startswith("$paneState =") and "Eval-Page" in line]
    assert len(initialisers) == 2, initialisers
    assert len(assignments) == 2, assignments
    for line in assignments:
        assert line.rstrip().endswith(".Trim()"), line
        assert "-replace" not in line, line


def test_no_probe_still_answers_a_bare_missing() -> None:
    """A regression to the old single word would make the split meaningless."""
    assert 'return "missing"' not in TEXT
    assert ": \"missing\"" not in TEXT
