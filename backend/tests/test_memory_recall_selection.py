"""#487 M1 selection, ordering, budget and the three states.

``docs/architecture/LONGTERM_MEMORY_CONTRACT.md`` §4.4 (what must be raised),
§4.5 (total order) and §4.2 (budget + honest omission), i.e. §8.2 #3, #4, #8, #9
and the three-state requirement of §5.4.

The scenarios run through the real resolver against a seeded database; nothing
here hand-builds a projection.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.services import study_thread_service
from app.services.agent import learning_context, prompt
from app.services.agent import recall_projection as recall
from tests.support.memory_recall_fixtures import (
    SHARED_STEM,
    Seeded,
    add_judgment_questions,
    answer_wrong,
    init_recall_db,
    seed_document,
    seed_review_task,
    seed_thread,
    stub_material_reader,
)

SNAPSHOT_AT = "2026-01-02T00:00:00+00:00"


@pytest.fixture()
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = init_recall_db(tmp_path)
    stub_material_reader(monkeypatch, db_path)
    return db_path


def _context(db: Path, unit_id: str) -> learning_context.LearningContext:
    return learning_context.resolve_learning_context(
        db_path=db,
        document_id="doc-1",
        learning_unit_id=unit_id,
        snapshot_at=SNAPSHOT_AT,
    )


def _projection(context: learning_context.LearningContext) -> recall.RecallProjection:
    assert context.recall is not None
    return context.recall


def test_pending_action_is_always_recalled_first(db: Path) -> None:
    """P1: an unfinished action is raised without the user asking for it."""

    units = seed_document(db, unit_count=1)
    seeded = Seeded(db_path=db, document_id="doc-1", unit_ids=units)
    add_judgment_questions(db, units[0], ("q-a1",))
    answer_wrong(seeded, ("q-a1",))
    task_id = seed_review_task(seeded, "q-a1")
    seed_thread(db, thread_id="thr-a", unit_id=units[0], next_action="把结论再讲一遍")

    projection = _projection(_context(db, units[0]))

    assert projection.candidates[0].kind == recall.KIND_PENDING_ACTION
    pending = {
        candidate.ref()
        for candidate in projection.candidates
        if candidate.kind == recall.KIND_PENDING_ACTION
    }
    assert f"{recall.DOMAIN_REVIEW_TASK}:{task_id}" in pending
    assert f"{recall.DOMAIN_THREAD}:thr-a" in pending
    # The action key is what makes it this run's action.
    assert all(
        recall.KEY_SAME_ACTION in candidate.matched_keys
        for candidate in projection.candidates
        if candidate.kind == recall.KIND_PENDING_ACTION
    )


def test_repeated_weakness_is_recalled_without_mastery_claim(db: Path) -> None:
    """P2: the same concept twice is a teaching input, never a verdict."""

    units = seed_document(db, unit_count=1)
    seeded = Seeded(db_path=db, document_id="doc-1", unit_ids=units)
    add_judgment_questions(db, units[0], ("q-a1", "q-a2"), stem=SHARED_STEM)
    answer_wrong(seeded, ("q-a1", "q-a2"))

    projection = _projection(_context(db, units[0]))

    recurrences = [
        candidate
        for candidate in projection.candidates
        if candidate.kind == recall.KIND_WEAKNESS_RECURRENCE
    ]
    assert len(recurrences) == 1, "P2 is one teaching input, not one per row"
    candidate = recurrences[0]
    assert recall.KEY_SAME_WEAKNESS in candidate.matched_keys
    assert "2 次" in candidate.summary
    for forbidden in ("已掌握", "未掌握", "掌握"):
        assert forbidden not in candidate.summary
    assert candidate.verbatim_allowed is False


def test_a_single_occurrence_is_not_a_recurrence(db: Path) -> None:
    """K2's negative: one row is same-material evidence, not "it keeps happening"."""

    units = seed_document(db, unit_count=1)
    seeded = Seeded(db_path=db, document_id="doc-1", unit_ids=units)
    add_judgment_questions(db, units[0], ("q-a1",))
    answer_wrong(seeded, ("q-a1",))

    projection = _projection(_context(db, units[0]))

    weakness_kinds = {
        candidate.kind
        for candidate in projection.candidates
        if candidate.domain == recall.DOMAIN_WEAKNESS
    }
    assert weakness_kinds == {recall.KIND_SAME_MATERIAL_EVIDENCE}
    assert all(
        recall.KEY_SAME_WEAKNESS not in candidate.matched_keys
        for candidate in projection.candidates
    )


#: §4.5 sorts on ``occurredOn`` descending as well as on kind, domain and id.
#: A test that rebuilds the key without the instant only passes while the seed
#: happens to write both rows in the same second, which is how this assertion
#: flaked in CI. The instants are owned here instead; both precede
#: ``SNAPSHOT_AT``.
SAME_INSTANT = "2026-01-01T10:00:00+00:00"
LATER_INSTANT = "2026-01-01T10:00:01+00:00"


def _seed_pending_pair(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    review_at: str,
    thread_at: str,
) -> tuple[str, str]:
    """One pending review task and one pending thread, at instants we choose.

    A historical ``review_tasks`` row is a synthetic fact, so its timestamp is
    written with the row. The thread is written by its real command owner, so
    the owner's clock is frozen while it runs rather than the row being edited
    afterwards.
    """

    units = seed_document(db, unit_count=1)
    seeded = Seeded(db_path=db, document_id="doc-1", unit_ids=units)
    add_judgment_questions(db, units[0], ("q-a1", "q-a2"))
    answer_wrong(seeded, ("q-a1", "q-a2"))
    task_id = seed_review_task(seeded, "q-a1", created_at=review_at)
    with monkeypatch.context() as frozen:
        frozen.setattr(study_thread_service, "_now", lambda: thread_at)
        seed_thread(db, thread_id="thr-a", unit_id=units[0], next_action="再讲一次")
    return units[0], task_id


def _refs(projection: recall.RecallProjection, kind: str) -> list[str]:
    """The recalled entities of one kind, in the order the projection kept."""

    return [
        candidate.ref() for candidate in projection.candidates if candidate.kind == kind
    ]


def _occurred(projection: recall.RecallProjection) -> dict[str, str | None]:
    return {candidate.ref(): candidate.occurred_on for candidate in projection.candidates}


def _assert_stable(
    first: recall.RecallProjection, second: recall.RecallProjection
) -> None:
    """Same database state, same bytes, same omission count (§4.5)."""

    assert first.to_wire() == second.to_wire()
    assert first.omitted_count == second.omitted_count
    # Total order: no two candidates share an identity, so nothing can swap.
    assert len({(c.kind, c.domain, c.id) for c in first.candidates}) == len(
        first.candidates
    )


def test_pending_actions_in_the_same_second_tie_break_by_ref_domain(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§4.5: equal ``occurredOn`` falls through to ``ref.domain`` ascending."""

    unit_id, task_id = _seed_pending_pair(
        db, monkeypatch, review_at=SAME_INSTANT, thread_at=SAME_INSTANT
    )
    thread_ref = f"{recall.DOMAIN_THREAD}:thr-a"
    task_ref = f"{recall.DOMAIN_REVIEW_TASK}:{task_id}"

    first = _projection(_context(db, unit_id))
    second = _projection(_context(db, unit_id))

    _assert_stable(first, second)
    # The tie is on a real shared instant, not on a missing date sorting last.
    assert _occurred(first)[task_ref] == _occurred(first)[thread_ref] == SAME_INSTANT
    assert _refs(first, recall.KIND_PENDING_ACTION) == [task_ref, thread_ref]


def test_a_newer_pending_action_is_recalled_before_an_older_one(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§4.5: ``occurredOn`` descending outranks the domain tie-break."""

    unit_id, task_id = _seed_pending_pair(
        db, monkeypatch, review_at=SAME_INSTANT, thread_at=LATER_INSTANT
    )
    thread_ref = f"{recall.DOMAIN_THREAD}:thr-a"
    task_ref = f"{recall.DOMAIN_REVIEW_TASK}:{task_id}"

    first = _projection(_context(db, unit_id))
    second = _projection(_context(db, unit_id))

    _assert_stable(first, second)
    assert _occurred(first)[task_ref] == SAME_INSTANT
    assert _occurred(first)[thread_ref] == LATER_INSTANT
    # Newest first, even though ``review_tasks`` sorts before ``study_threads``.
    assert _refs(first, recall.KIND_PENDING_ACTION) == [thread_ref, task_ref]


def test_budget_truncates_and_names_the_omitted_count(db: Path) -> None:
    """§4.2: three items, 600 characters, and the exact number left out."""

    units = seed_document(db, unit_count=1)
    seeded = Seeded(db_path=db, document_id="doc-1", unit_ids=units)
    questions = ("q-a1", "q-a2", "q-a3", "q-a4")
    add_judgment_questions(db, units[0], questions)
    answer_wrong(seeded, questions)
    for question in questions[:3]:
        seed_review_task(seeded, question)
    seed_thread(db, thread_id="thr-a", unit_id=units[0], next_action="再讲一次")

    projection = _projection(_context(db, units[0]))

    assert len(projection.candidates) == learning_context.MAX_RECALL_ITEMS == 3
    assert projection.omitted_count >= 1
    assert all(
        len(candidate.summary) <= learning_context.MAX_THREAD_QUOTE_CHARS
        for candidate in projection.candidates
    )
    rendered = prompt.render_recall_section(projection.to_wire())
    assert f"另有 {projection.omitted_count} 条此前的记录因本次预算没有发送" in rendered


def test_character_budget_can_bind_before_the_item_budget(db: Path) -> None:
    """The second bound is characters, and it reports itself too."""

    units = seed_document(db, unit_count=1)
    seeded = Seeded(db_path=db, document_id="doc-1", unit_ids=units)
    add_judgment_questions(db, units[0], ("q-a1", "q-a2"))
    answer_wrong(seeded, ("q-a1", "q-a2"))

    context = _context(db, units[0])
    full = _projection(context)
    squeezed = recall.recall_prior_records(
        context,
        db_path=db,
        read_at=context.snapshot_at,
        budget_chars=len(full.candidates[0].summary),
    )

    assert len(squeezed.candidates) == 1
    assert squeezed.omitted_count == full.omitted_count + len(full.candidates) - 1
    assert squeezed.omitted_chars > 0
    assert squeezed.budget_chars == len(full.candidates[0].summary)


def test_three_states_are_distinguishable(db: Path) -> None:
    """§5.4: recalled / none / unavailable are three answers, not two."""

    units = seed_document(db, unit_count=1)

    # No binding at all: recall was never authorised (R3), which is not "empty".
    unbound = learning_context.resolve_learning_context(
        db_path=db, snapshot_at=SNAPSHOT_AT
    )
    assert _projection(unbound).state == recall.STATE_UNAVAILABLE
    assert _projection(unbound).rejections[recall.RULE_NO_REQUEST] == 1

    # Authorised, read, and genuinely nothing to recall.
    empty = _context(db, units[0])
    assert _projection(empty).state == recall.STATE_NONE

    seeded = Seeded(db_path=db, document_id="doc-1", unit_ids=units)
    add_judgment_questions(db, units[0], ("q-a1",))
    answer_wrong(seeded, ("q-a1",))
    assert _projection(_context(db, units[0])).state == recall.STATE_RECALLED


def test_read_failure_never_becomes_the_none_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§4.6: "cannot read" is raised, so it can never be rendered as "no records"."""

    db_path = init_recall_db(tmp_path)
    stub_material_reader(monkeypatch, db_path)
    units = seed_document(db_path, unit_count=1)
    seeded = Seeded(db_path=db_path, document_id="doc-1", unit_ids=units)
    add_judgment_questions(db_path, units[0], ("q-a1",))
    answer_wrong(seeded, ("q-a1",))
    context = _context(db_path, units[0])
    assert _projection(context).state == recall.STATE_RECALLED

    def _broken(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(recall, "read_rows", _broken)
    with pytest.raises(learning_context.ContextSourceUnavailable):
        recall.recall_prior_records(context, db_path=db_path)
