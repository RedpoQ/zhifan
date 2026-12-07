"""Regression tests for the verdicts inside ``scripts/verify-desktop-cua.py``.

The script itself drives the shipped Windows portable package through
``cua-driver`` and WebView2, which this lane does not have
(``docs/DESKTOP_VERIFICATION.md``). What it *decides* is pure: which UIA link
names a card, and whether today's queue page is allowed to show that card.

#590 rewrote both decisions and #600 proved them with a throwaway script under
``/tmp``, so nothing in the repository would have caught a regression. These
tests pin the two properties the script must never lose:

* the card id is matched in the raw form *and* in the percent-encoded form
  ``dueReviewPath`` produces (``release:unit-1`` -> ``release%3Aunit-1``); the
  tree carries whichever form the href had, so matching one form only reports a
  queued card as missing;
* today's queue is judged in both directions -- due and not yet counted today
  must be on the page, counted today must be off it -- and a page that is full
  makes a card invisible, never unqueued.

Every failure shape below is asserted as a FAIL with the reason, because the
script's contract is "no silent skip": a verdict that cannot be established
fails loudly instead of passing.
"""

from __future__ import annotations

import importlib.util
import sqlite3
import sys
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "verify-desktop-cua.py"

CARD = "release:unit-1"
ENCODED_CARD = "release%3Aunit-1"
OBJECTIVE_CARD = "release:objective:9f3c1a"
#: The instant every verdict below is taken. Fixed so `due_at` comparisons and
#: the "counted since local midnight" window cannot drift with the wall clock.
NOW = datetime(2026, 3, 4, 9, 30, tzinfo=UTC)
DUE = "2026-03-04T08:00:00+00:00"
NOT_DUE = "2026-03-05T08:00:00+00:00"


@lru_cache(maxsize=1)
def _script():
    """Load the driver by path; it has no import-time side effects and no main() call.

    The module is registered in ``sys.modules`` before execution because
    ``from __future__ import annotations`` makes the dataclasses resolve their
    field types by module name.
    """
    spec = importlib.util.spec_from_file_location("verify_desktop_cua_script", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _tree(*hrefs: str) -> str:
    """A UIA tree as the driver renders it: one Hyperlink per due card."""
    lines = ["- [4] List \"今日到期卡\""]
    for index, href in enumerate(hrefs):
        lines.append(
            f'  - [{10 + index}] Hyperlink "{href}" '
            f'[href="http://tauri.localhost/review/due/{href}"]'
        )
    return "\n".join(lines)


def _card_row(
    root: Path, *, due_at: str | None, counted_today: int = 0, card_id: str = CARD
) -> Path:
    """A package data root holding just the tables ``_queue_verdict`` reads.

    ``counted_today`` becomes that many ``release_review_attempts`` rows with
    ``counts_toward_daily_limit = 1``, joined to ``answer_attempts`` created
    after local midnight -- exactly what ``reviewed_release_targets_since``
    counts and what keeps a target off the rest of today's queue.
    """
    path = root / "index" / "zhifan.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.executescript(
            "create table fsrs_cards (id text primary key, due_at text);"
            "create table answer_attempts (id text primary key, created_at text);"
            "create table release_review_attempts ("
            "  attempt_id text primary key, card_id text, counts_toward_daily_limit integer);"
        )
        if due_at is not None:
            conn.execute("insert into fsrs_cards (id, due_at) values (?, ?)", (card_id, due_at))
        for index in range(counted_today):
            attempt_id = f"attempt-{index}"
            conn.execute(
                "insert into answer_attempts (id, created_at) values (?, ?)",
                (attempt_id, NOW.isoformat()),
            )
            conn.execute(
                "insert into release_review_attempts"
                " (attempt_id, card_id, counts_toward_daily_limit) values (?, ?, 1)",
                (attempt_id, card_id),
            )
        conn.commit()
    finally:
        conn.close()
    return path


class _Ctx:
    """The slice of ``Context`` a queue verdict needs: the data root to read."""

    def __init__(self, db_path: Path):
        self.db_path = db_path


def _verdict(db_path: Path, *hrefs: str) -> tuple[bool, list[str]]:
    return _script()._queue_verdict(_Ctx(db_path), CARD, _tree(*hrefs), NOW)


# --- card identity is matched in both forms -------------------------------


@pytest.mark.parametrize("card_id", [CARD, OBJECTIVE_CARD])
def test_card_forms_carry_the_raw_and_the_percent_encoded_identity(card_id: str) -> None:
    """`dueReviewPath` percent-encodes the id; UIA reports the href it was given."""
    forms = _script()._card_forms(card_id)

    assert card_id in forms
    assert card_id.replace(":", "%3A") in forms


def test_card_forms_do_not_invent_a_second_form_for_a_plain_id() -> None:
    assert _script()._card_forms("card-1") == ("card-1",)


def test_tree_has_recognises_the_percent_encoded_href() -> None:
    """The #590 bug: matching only the raw form reported a queued card as missing."""
    module = _script()

    assert module._tree_has(_tree(ENCODED_CARD), CARD)
    assert module._tree_has(_tree(CARD), CARD)
    assert not module._tree_has(_tree("release%3Aunit-2"), CARD)


def test_queue_cards_decodes_the_hrefs_it_reads() -> None:
    queued = _script()._queue_cards(_tree(ENCODED_CARD, "release%3Aobjective%3A9f3c1a"))

    assert queued == {CARD, OBJECTIVE_CARD}


# --- today's queue, judged in both directions -----------------------------


def test_due_card_counted_today_must_not_be_on_the_queue(tmp_path: Path) -> None:
    db = _card_row(tmp_path, due_at=DUE, counted_today=1)

    ok, notes = _verdict(db, CARD)

    assert ok is False
    assert any("FAIL" in note and "计过" in note for note in notes)


def test_due_card_not_counted_today_must_be_on_the_queue(tmp_path: Path) -> None:
    db = _card_row(tmp_path, due_at=DUE)

    ok, notes = _verdict(db)

    assert ok is False
    assert any("FAIL" in note and "不在今日到期卡上" in note for note in notes)


def test_due_card_not_counted_today_passes_when_it_is_queued(tmp_path: Path) -> None:
    db = _card_row(tmp_path, due_at=DUE)

    ok, notes = _verdict(db, CARD)

    assert ok is True
    assert not any("FAIL" in note for note in notes)


def test_due_card_counted_today_passes_when_it_is_gone_from_the_queue(tmp_path: Path) -> None:
    db = _card_row(tmp_path, due_at=DUE, counted_today=1)

    ok, notes = _verdict(db)

    assert ok is True
    assert not any("FAIL" in note for note in notes)


def test_percent_encoded_href_satisfies_the_not_counted_direction(tmp_path: Path) -> None:
    """The regression at verdict level: an encoded link IS the card, so no FAIL."""
    db = _card_row(tmp_path, due_at=DUE)

    ok, notes = _verdict(db, ENCODED_CARD)

    assert ok is True, notes
    assert not any("FAIL" in note for note in notes)


def test_card_named_only_in_its_encoded_form_is_still_on_the_queue(tmp_path: Path) -> None:
    """UIA can report the id encoded in the control's name, with no due href to read.

    ``_queue_cards`` only sees ``/review/due/`` hrefs, so this shape is decided by
    ``_tree_has`` alone -- the branch #590 added. Matching the raw form only makes
    a card that is on the page look absent and the verdict fail.
    """
    db = _card_row(tmp_path, due_at=DUE)
    tree = _tree("release%3Aunit-2") + f'\n  - [20] Hyperlink "{ENCODED_CARD}"'

    ok, notes = _script()._queue_verdict(_Ctx(db), CARD, tree, NOW)

    assert ok is True, notes
    assert not any("FAIL" in note for note in notes)


def test_full_page_makes_a_queued_card_invisible_not_unqueued(tmp_path: Path) -> None:
    """Five cards fill the page; the sixth is due and not counted, so absence is fine."""
    db = _card_row(tmp_path, due_at=DUE)
    others = [f"release%3Aunit-{index}" for index in range(2, 7)]

    ok, notes = _verdict(db, *others)

    assert len(others) == 5
    assert ok is True, notes
    assert any("页已满=True" in note for note in notes)
    assert not any("FAIL" in note for note in notes)


def test_card_that_is_not_due_must_not_be_on_the_queue(tmp_path: Path) -> None:
    db = _card_row(tmp_path, due_at=NOT_DUE)

    ok, notes = _verdict(db, CARD)

    assert ok is False
    assert any("FAIL" in note and "还没到期" in note for note in notes)


def test_card_without_a_schedule_fails_loudly_instead_of_passing(tmp_path: Path) -> None:
    db = _card_row(tmp_path, due_at=None)

    ok, notes = _verdict(db, CARD)

    assert ok is False
    assert any("fsrs_cards" in note for note in notes)
