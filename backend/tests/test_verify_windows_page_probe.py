"""A page probe has to name which of three failures it saw.

An `absent` selector, a pane stuck at a non-terminal `data-state`, and a probe
that returned nothing at all send a reader to three different places. The driver
used to answer `missing` for all of them and then say "the page has no
[data-testid=...]", which is only true for the first one — that wording sent at
least one investigation to the wrong place.

The split used to live in PowerShell strings, so the only way to hold it was to
search the driver's text for those strings. Three review rounds walked through
that: `-replace 'pending','ready'` appended to the assignment stayed green,
`$paneState = $paneState.Replace(...)` on its own line stayed green, and turning
`pending` into `Add-Action` while moving the detail back to `Add-Blocked` stayed
green too. The same text search also went red on honest edits: wrapping the
assignment, calling `.TrimEnd()`, adding a trailing comment.

So the criteria now live in `desktop/scripts/page-probe-criteria.js` and these
tests *execute* that file with node against synthetic DOMs. A relaxed split goes
red here because the answer changes, not because a string moved.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "desktop" / "scripts"
DRIVER = SCRIPTS / "verify-windows.ps1"
CRITERIA = SCRIPTS / "page-probe-criteria.js"
TEXT = DRIVER.read_text(encoding="utf-8")

EXPLAINER_SELECTOR = "[data-testid=workbench-view-status-model]"
THREAD_SELECTOR = "[data-testid=thread-task-overview]"
TITLE = "导数的含义"

HARNESS = """
function fakeDocument(spec) {
  const element = spec.element || null
  return {
    querySelector(selector) {
      if (!element || selector !== element.selector) return null
      return {
        getAttribute: (name) =>
          name === 'data-state' && element.dataState !== undefined ? element.dataState : null,
      }
    },
    body: { innerText: spec.bodyText || '' },
  }
}
const answers = cases.map((one) => {
  globalThis.document = fakeDocument(one.dom || {})
  return PageProbeCriteria[one.probe](one.settings || {})
})
console.log(JSON.stringify(answers))
"""


def verdicts(cases: list[dict]) -> list[dict]:
    """Run the driver's own criteria file and return what it decided.

    ``cases`` carry a probe name, a DOM shape and the settings the driver would
    pass. The harness only reads the page: what counts as `ready`, what counts as
    blocked, and what a stuck pane says are all answered by the file under test.
    """
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to execute the page probe criteria")
    program = (
        CRITERIA.read_text(encoding="utf-8")
        + "\nconst cases = "
        + json.dumps(cases, ensure_ascii=False)
        + "\n"
        + HARNESS
    )
    result = subprocess.run([node, "-e", program], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def explainer(dom: dict, waited: int = 12) -> dict:
    case = {
        "probe": "explainerPane",
        "dom": dom,
        "settings": {"waitedSeconds": waited, "route": "/threads/t1", "artifactId": "a1"},
    }
    return verdicts([case])[0]


def thread(dom: dict, waited: int = 9, title: str = TITLE) -> dict:
    case = {
        "probe": "threadPage",
        "dom": dom,
        "settings": {"waitedSeconds": waited, "route": "/threads/t1", "title": title},
    }
    return verdicts([case])[0]


def explainer_showing(data_state: str | None) -> dict:
    element: dict = {"selector": EXPLAINER_SELECTOR}
    if data_state is not None:
        element["dataState"] = data_state
    return {"element": element}


def test_the_split_has_one_source_and_the_driver_only_polls_it() -> None:
    """The criteria must not come back into the driver as a second literal copy."""
    assert CRITERIA.is_file(), f"the criteria module is gone: {CRITERIA}"
    assert "page-probe-criteria.js" in TEXT, "the driver no longer reads the criteria module"
    for selector in (EXPLAINER_SELECTOR, THREAD_SELECTOR):
        assert selector not in TEXT, (
            f"{selector} is written in the driver again; the DOM reading belongs to "
            "page-probe-criteria.js, where these tests can execute it"
        )
    for name in ("explainer-renders-in-page", "no-material-thread-page-renders"):
        assert name not in TEXT, (
            f"{name} is named in the driver again; the verdict and its check name come from "
            "the criteria module"
        )
    assert TEXT.count("Add-ProbeVerdict $paneVerdict") == 2, (
        "each probe hands one verdict to one place; a second wiring would decide twice"
    )


def test_the_one_wiring_reads_pass_and_blocked_from_the_verdict() -> None:
    """The driver's only judgement is bookkeeping: blocked, or the verdict's pass.

    This is the one shape a text assertion can still reach, so it is kept as
    narrow as possible: exactly one branch each, both reading the verdict.
    """
    start = TEXT.index("function Add-ProbeVerdict")
    body = TEXT[start : TEXT.index("\nfunction ", start + 1)]
    assert body.count("Add-Blocked") == 1, "a second Blocked branch puts a hang back in the lane-gap bucket"
    assert body.count("Add-Check") == 1, "a second Check branch would report a probe twice"
    assert "$Verdict.blocked" in body, "the Blocked branch must read the verdict's own blocked"
    assert "$Verdict.pass" in body, "the Check branch must read the verdict's own pass"


def test_an_absent_selector_reads_apart_from_a_pane_that_never_settles() -> None:
    """Selector gone, or element present without a terminal state — not one word."""
    absent = explainer({"element": None})
    stuck = explainer(explainer_showing(None))

    assert absent["state"] == "absent"
    assert stuck["state"] == "pending"
    assert "元素根本不存在" in absent["detail"]
    assert "元素根本不存在" not in stuck["detail"]


def test_only_a_terminal_ready_passes_and_only_a_terminal_answer_stops_the_wait() -> None:
    """Splitting the wording must not widen what counts as success."""
    words = ["ready", "failed", "pending", "loading", "done", "", "Ready", " ready", "absent"]
    answers = verdicts(
        [
            {
                "probe": "explainerPane",
                "dom": explainer_showing(word),
                "settings": {"waitedSeconds": 3, "route": "/threads/t1", "artifactId": "a1"},
            }
            for word in words
        ]
    )

    passing = [word for word, answer in zip(words, answers) if answer["pass"]]
    terminal = [word for word, answer in zip(words, answers) if answer["done"]]
    assert passing == ["ready"], f"these states passed a probe that must only pass a ready pane: {passing}"
    assert terminal == ["ready", "failed"], f"the wait stopped on a non-terminal state: {terminal}"


def test_a_stuck_pane_says_which_state_it_is_stuck_in() -> None:
    """The failed check's detail carries the state, the wait and the cause."""
    stuck = explainer(explainer_showing("loading"), waited=90)

    assert "data-state=[loading]" in stuck["detail"]
    assert "waited=90s" in stuck["detail"]
    assert "而不是改判据" in stuck["detail"]


def test_a_stuck_explainer_pane_fails_the_check_instead_of_disappearing() -> None:
    """Only an absent element is a lane gap; a pane that never settles is a failure.

    Reporting a stuck pane as ``BLOCKED`` reads as "this lane could not run" and is
    invisible to anyone scanning ``checks.json`` for failures.
    """
    absent = explainer({"element": None})
    stuck = explainer(explainer_showing("loading"))
    failed = explainer(explainer_showing("failed"))

    assert absent["blocked"] is True
    assert absent["pass"] is False
    assert "工件已由 API 与数据库断言" in absent["detail"]
    for answer in (stuck, failed):
        assert answer["blocked"] is False, "a pane that is on the page cannot be a lane gap"
        assert answer["pass"] is False


def test_the_thread_page_reads_the_fixture_title_and_the_error_text() -> None:
    """The thread page is a different probe: absence there is a failure, not a gap."""
    page = {"element": {"selector": THREAD_SELECTOR}}
    absent = thread({"element": None})
    error = thread({**page, "bodyText": "出错了，无法打开"})
    rendered = thread({**page, "bodyText": f"本线程：{TITLE}"})
    other = thread({**page, "bodyText": "侧边栏里有别的线程"})
    empty_title = thread({**page, "bodyText": f"本线程：{TITLE}"}, title="")

    assert absent["state"] == "absent"
    assert absent["blocked"] is False, "a missing thread page is a failure, not a lane that could not run"
    assert absent["pass"] is False
    assert error["state"] == "failed"
    assert rendered["state"] == "ready" and rendered["pass"] is True
    assert other["state"] == "pending"
    assert empty_title["state"] == "pending", "an empty title would match every page"


def test_the_fixture_title_has_one_source() -> None:
    """A second copy of the title would wait forever for text nobody sends.

    The no-material journey creates its thread with a literal title and the page probe
    waits for that same title to be painted. Two copies of the string drift silently:
    the check reports a page stuck in ``pending``, which points the reader at the
    product instead of at the fixture.
    """
    assert TEXT.count(TITLE) == 1, (
        "the fixture title is written more than once; the probe must read $threadTitle"
    )
    assert TITLE not in CRITERIA.read_text(encoding="utf-8"), (
        "the criteria module must receive the title as an argument, not carry its own copy"
    )
    assert "__THREAD_TITLE__" not in TEXT, (
        "the placeholder is gone: the title now travels as a JSON argument, so a title "
        "holding a quote cannot break the probe script"
    )


def test_no_probe_still_answers_a_bare_missing() -> None:
    """A regression to the old single word would make the split meaningless."""
    assert 'return "missing"' not in TEXT
    assert ': "missing"' not in TEXT
    criteria = CRITERIA.read_text(encoding="utf-8")
    assert "'missing'" not in criteria
    assert '"missing"' not in criteria
