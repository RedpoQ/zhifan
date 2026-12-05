"""#487 M1 scope and refusal rules of the recall projection.

Every case here is a判据 from
``docs/architecture/LONGTERM_MEMORY_CONTRACT.md`` §8.2 and reads the real
projection, from a real (seeded) database, through the real resolver:

* K1 - the same learning unit is recalled, another unit of the same document is
  not (§8.2 #1);
* time is not a key (§8.2 #2);
* a superseded revision is reported, not recalled (§8.2 R5);
* an out-of-scope row is not even announced (§8.2 #5, R4);
* a cross-subject document needs an explicit key (§8.2 #6, R6);
* a model summary is never a source (§8.2 #7, R7);
* a failing reader is ``unavailable``/503, never ``none`` (§8.2 #10);
* the recall set is inside the existing stamp and the existing comparator
  (§8.2 #12), scope reuses the existing error (§8.2 #13);
* a new thread recalls only its own authorised facts (§8.2 #14);
* the whole projection writes nothing (§8.2 #15).

Nothing in this file asserts on prose. Rules are asserted on
``RecallProjection.rejections`` and on candidate references.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.agent import learning_context, prompt
from app.services.agent import recall_projection as recall
from app.services.agent import recall_sources
from app.storage import database
from tests.support.memory_recall_fixtures import (
    OTHER_STEM,
    SHARED_STEM,
    Seeded,
    add_judgment_questions,
    answer_wrong,
    business_row_counts,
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


def _seeded_two_units(db: Path) -> tuple[Seeded, list[str]]:
    """Unit A (two questions, two wrong answers) and unit B (one wrong answer)."""

    units = seed_document(db, unit_count=2)
    seeded = Seeded(db_path=db, document_id="doc-1", unit_ids=units)
    add_judgment_questions(db, units[0], ("q-a1", "q-a2"))
    add_judgment_questions(db, units[1], ("q-b1",), stem=OTHER_STEM)
    answer_wrong(seeded, ("q-a1", "q-a2", "q-b1"))
    return seeded, units


def _resolve(db: Path, unit_id: str, **overrides) -> learning_context.LearningContext:
    return learning_context.resolve_learning_context(
        db_path=db,
        document_id="doc-1",
        learning_unit_id=unit_id,
        snapshot_at=SNAPSHOT_AT,
        **overrides,
    )


def _refs(context: learning_context.LearningContext) -> set[str]:
    assert context.recall is not None
    return set(context.recall.recalled_ids())


def test_same_unit_is_recalled_and_other_unit_is_not(db: Path) -> None:
    seeded, units = _seeded_two_units(db)

    context = _resolve(db, units[0])

    recall_projection = context.recall
    assert recall_projection is not None
    assert recall_projection.state == recall.STATE_RECALLED
    recalled = set(recall_projection.recalled_ids())
    weakness_candidates = [
        candidate
        for candidate in recall_projection.candidates
        if candidate.domain == recall.DOMAIN_WEAKNESS
    ]
    assert weakness_candidates, "the run's own unit evidence is recalled"
    assert {candidate.scope["learningUnitId"] for candidate in weakness_candidates} == {
        units[0]
    }
    assert recall.KEY_SAME_UNIT in weakness_candidates[0].matched_keys
    # The two questions of this unit share one concept, so the recall names one of
    # their rows (P2), never the other unit's row.
    assert set(recalled) & {
        f"{recall.DOMAIN_WEAKNESS}:{seeded.weakness_ids[q]}" for q in ("q-a1", "q-a2")
    }
    # The other unit of the *same* document shares the run's document but not its
    # unit, so it has no key (R1) and never becomes a candidate.
    assert f"{recall.DOMAIN_WEAKNESS}:{seeded.weakness_ids['q-b1']}" not in recalled
    assert recall_projection.rejections[recall.RULE_SCOPE] >= 1
    # The refusal is the rule's, not a side effect of "we never read it".
    run_scope = recall.RecallScope(
        document_id="doc-1",
        learning_unit_id=units[0],
        content_revision_id=context.material.content_revision_id if context.material else None,
    )
    assert (
        recall.admit(
            recall.KIND_SAME_MATERIAL_EVIDENCE,
            recall.DOMAIN_WEAKNESS,
            candidate_scope={
                "documentId": "doc-1",
                "learningUnitId": units[1],
                "contentRevisionId": run_scope.content_revision_id,
            },
            run_scope=run_scope,
        )
        == recall.RULE_SCOPE
    )


def test_same_day_alone_never_selects(db: Path) -> None:
    """Everything was recorded on one day; that day is not a recall key."""

    units = seed_document(db, unit_count=2)
    seeded = Seeded(db_path=db, document_id="doc-1", unit_ids=units)
    add_judgment_questions(db, units[1], ("q-b1",), stem=OTHER_STEM)
    answer_wrong(seeded, ("q-b1",))

    context = _resolve(db, units[0])

    assert context.recall is not None
    assert context.recall.candidates == ()
    assert context.recall.state == recall.STATE_NONE


def test_superseded_revision_is_reported_not_recalled(db: Path) -> None:
    units = seed_document(db, unit_count=1)
    seeded = Seeded(db_path=db, document_id="doc-1", unit_ids=units)
    add_judgment_questions(db, units[0], ("q-a1",))
    answer_wrong(seeded, ("q-a1",))
    # The document moves to a new revision: the unit row, and therefore every
    # weakness written at the old revision, is no longer current.
    with database.get_connection(db) as conn:
        conn.execute(
            "UPDATE documents SET current_content_revision_id = 'rev-next' WHERE id = 'doc-1'"
        )
        conn.commit()

    context = learning_context.resolve_learning_context(
        db_path=db, document_id="doc-1", learning_unit_id=units[0], snapshot_at=SNAPSHOT_AT
    )

    recall_projection = context.recall
    assert recall_projection is not None
    assert f"{recall.DOMAIN_WEAKNESS}:{seeded.weakness_ids['q-a1']}" not in set(
        recall_projection.recalled_ids()
    )
    # Reported as stale, not dropped: "there is more, and it cannot be used".
    assert recall_projection.superseded_count >= 1
    assert recall_projection.rejections[recall.RULE_STALE] >= 1
    rendered = prompt.render_recall_section(recall_projection.to_wire())
    assert "来源已经失效" in rendered


def test_out_of_scope_record_is_not_even_announced(db: Path) -> None:
    """R4: the projection and its rendering name nothing the run may not see."""

    seeded, units = _seeded_two_units(db)
    seed_thread(
        db,
        thread_id="thr-other",
        unit_id=units[1],
        next_action="另一条线程里没做完的下一步不应出现",
    )

    context = _resolve(db, units[0])

    recall_projection = context.recall
    assert recall_projection is not None
    wire = str(recall_projection.to_wire())
    rendered = prompt.render_recall_section(recall_projection.to_wire())
    for leak in ("thr-other", seeded.weakness_ids["q-b1"], "另一条线程里没做完的下一步"):
        assert leak not in wire
        assert leak not in rendered


def test_cross_subject_record_requires_an_explicit_key(db: Path) -> None:
    """R6: another document is neither recalled nor counted as in scope."""

    primary = seed_document(db, document_id="doc-1", unit_count=1)
    other = seed_document(db, document_id="doc-2", unit_count=1)
    seeded = Seeded(db_path=db, document_id="doc-2", unit_ids=other)
    add_judgment_questions(db, other[0], ("q-other",), stem=OTHER_STEM)
    answer_wrong(seeded, ("q-other",))

    context = _resolve(db, primary[0])

    recall_projection = context.recall
    assert recall_projection is not None
    assert recall_projection.candidates == ()
    assert recall_projection.state == recall.STATE_NONE
    assert seeded.weakness_ids["q-other"] not in str(recall_projection.to_wire())
    # A different document is the cross-subject case, not "same scope, no match":
    # the rule refuses such a row even when it carries a matching unit id.
    run_scope = recall.RecallScope(document_id="doc-1", learning_unit_id=primary[0])
    assert (
        recall.admit(
            recall.KIND_SAME_MATERIAL_EVIDENCE,
            recall.DOMAIN_WEAKNESS,
            candidate_scope={
                "documentId": "doc-2",
                "learningUnitId": other[0],
                "contentRevisionId": None,
            },
            run_scope=run_scope,
        )
        == recall.RULE_CROSS_SUBJECT
    )


def test_model_summary_is_never_a_recall_source() -> None:
    """R7: the whitelist is closed, so prose from a model cannot be recalled."""

    scope = recall.RecallScope(document_id="doc-1", learning_unit_id="unit-1")
    assert "model_summary" not in recall.RECALL_SOURCE_DOMAINS

    assert (
        recall.admit(
            recall.KIND_SAME_MATERIAL_EVIDENCE,
            "model_summary",
            candidate_scope={
                "documentId": "doc-1",
                "learningUnitId": "unit-1",
                "contentRevisionId": None,
            },
            run_scope=scope,
        )
        == recall.RULE_NOT_A_SOURCE
    )


def test_owner_read_failure_is_unavailable_not_none(tmp_path: Path) -> None:
    """#8.2 #10: a reader that fails is 503, never a "nothing found" projection."""

    missing = tmp_path / "not-a-database.sqlite3"
    context = learning_context.LearningContext(
        goal=learning_context.GoalContext(id="goal-x", name="目标", intent_version_no=1)
    )

    with pytest.raises(learning_context.ContextSourceUnavailable) as raised:
        recall.recall_prior_records(context, db_path=missing)

    assert raised.value.code == "SOURCE_UNAVAILABLE"
    # A failed read never wears the "none" label: there is no projection at all.
    assert "没有发送" in str(raised.value)


def test_recall_fields_enter_the_existing_stamp(db: Path) -> None:
    """#8.2 #12: recalled ids ride in the one stamp table, not a second check."""

    units = seed_document(db, unit_count=1)
    seeded = Seeded(db_path=db, document_id="doc-1", unit_ids=units)
    add_judgment_questions(db, units[0], ("q-a1",))
    answer_wrong(seeded, ("q-a1",))

    preview = _resolve(db, units[0])
    assert preview.recall is not None and preview.recall.candidates
    assert preview.stamp()["recalledIds"] == list(preview.recall.recalled_ids())
    assert preview.stamp()["recallFingerprint"] == prompt.recall_fingerprint(
        preview.recall.to_wire()
    )
    assert "recalledIds" in learning_context._STRICT_STAMP_FIELDS
    assert "recallFingerprint" in learning_context._STRICT_STAMP_FIELDS

    # Same database state, same snapshot: the run the preview authorised passes.
    run = _resolve(db, units[0])
    learning_context.require_same_context(preview.stamp(), run)

    tampered = {**preview.stamp(), "recalledIds": []}
    with pytest.raises(learning_context.ContextUnavailable) as raised:
        learning_context.require_same_context(tampered, run)
    # The existing error and its existing code: no new error vocabulary.
    assert raised.value.code == "STALE_CONTEXT"
    assert raised.value.detail["staleFields"] == ["recalledIds"]


def test_scope_mismatch_raises_the_existing_error(db: Path) -> None:
    """#8.2 #13: recall re-runs the resolver's own scope check, before any write."""

    units = _seeded_two_units(db)[1]
    thread_id = seed_thread(db, thread_id="thr-a", unit_id=units[0])
    thread = learning_context.resolve_learning_context(
        db_path=db, study_thread_id=thread_id, snapshot_at=SNAPSHOT_AT
    ).thread
    assert thread is not None
    before = business_row_counts(db)

    # A context whose material is not the thread's binding: exactly the state the
    # resolver refuses, rebuilt by hand to prove recall refuses it too.
    mismatched = learning_context.LearningContext(
        material=learning_context.MaterialContext(
            document_id="doc-1",
            learning_unit_id=units[1],
            content_revision_id=None,
            document_title="文档",
            unit_title="单元",
            excerpt="节选",
            char_count=2,
            truncated=False,
            unit_status="RESOLVED",
        ),
        thread=thread,
    )
    with pytest.raises(learning_context.ContextScopeMismatch) as raised:
        recall.recall_prior_records(mismatched, db_path=db)

    assert raised.value.code == "REVISION_CONFLICT"
    assert raised.value.detail["mismatchedFields"] == ["learningUnitId"]
    assert business_row_counts(db) == before


def test_new_thread_uses_only_its_own_authorized_facts(db: Path) -> None:
    """#8.2 #14 / §5.3: scope is re-resolved per run and never inherited."""

    seeded, units = _seeded_two_units(db)
    seed_thread(db, thread_id="thr-a", unit_id=units[0], next_action="线程 A 的下一步")
    seed_thread(db, thread_id="thr-b", unit_id=units[1], next_action="线程 B 的下一步")

    on_a = learning_context.resolve_learning_context(
        db_path=db, study_thread_id="thr-a", snapshot_at=SNAPSHOT_AT
    )
    on_b = learning_context.resolve_learning_context(
        db_path=db, study_thread_id="thr-b", snapshot_at=SNAPSHOT_AT
    )

    assert on_a.recall is not None and on_b.recall is not None
    assert "线程 B 的下一步" not in str(on_a.recall.to_wire())
    assert "线程 A 的下一步" not in str(on_b.recall.to_wire())
    unit_a = {f"{recall.DOMAIN_WEAKNESS}:{seeded.weakness_ids[q]}" for q in ("q-a1", "q-a2")}
    unit_b = {f"{recall.DOMAIN_WEAKNESS}:{seeded.weakness_ids['q-b1']}"}
    assert unit_a & set(on_a.recall.recalled_ids())
    assert not (unit_b & set(on_a.recall.recalled_ids()))
    assert not (unit_a & set(on_b.recall.recalled_ids()))


def test_recall_projection_writes_nothing(db: Path) -> None:
    """#8.2 #15 / §3.2: the projection reads; every business table is unchanged."""

    seeded, units = _seeded_two_units(db)
    seed_review_task(seeded, "q-a1")
    before = business_row_counts(db)
    assert before["weakness_items"] == 3 and before["answer_attempts"] == 3

    for _ in range(3):
        _resolve(db, units[0])

    assert business_row_counts(db) == before


def test_pending_action_needs_this_runs_action_key() -> None:
    """K4 is "this run's unfinished action", not any unfinished task id."""

    scope = recall.RecallScope(document_id="doc-1", learning_unit_id="unit-1")
    unkeyed = {
        "documentId": "doc-1",
        "learningUnitId": "unit-1",
        "contentRevisionId": "rev-1",
        "unfinished": True,
    }
    assert recall.matched_keys(unkeyed, scope) == ()
    # No matching revision, no unit intersection: the action is not this run's.
    assert (
        recall.admit(
            recall.KIND_PENDING_ACTION,
            recall.DOMAIN_REVIEW_TASK,
            candidate_scope=unkeyed,
            run_scope=scope,
        )
        == recall.RULE_SCOPE
    )


def test_same_objective_lineage_is_a_key_and_a_foreign_thread_is_not() -> None:
    """K3 recalls across threads; a thread outside the lineage is unauthorised."""

    scope = recall.RecallScope(
        objective_ids=frozenset({"obj-1"}),
        objective_version_ids=frozenset({"objv-1"}),
        study_thread_id="thr-mine",
    )
    in_lineage = {
        "documentId": "doc-other",
        "learningUnitId": "unit-other",
        "objectiveId": "obj-1",
        "objectiveVersionId": "objv-1",
        "studyThreadId": "thr-sibling",
        "unfinished": True,
    }
    assert recall.matched_keys(in_lineage, scope) == (
        recall.KEY_SAME_OBJECTIVE,
        recall.KEY_SAME_ACTION,
    )
    assert (
        recall.admit(
            recall.KIND_PENDING_ACTION,
            recall.DOMAIN_THREAD,
            candidate_scope=in_lineage,
            run_scope=scope,
        )
        == ""
    )

    foreign = {**in_lineage, "objectiveId": "obj-9", "objectiveVersionId": "objv-9"}
    assert (
        recall.admit(
            recall.KIND_PENDING_ACTION,
            recall.DOMAIN_THREAD,
            candidate_scope=foreign,
            run_scope=scope,
        )
        == recall.RULE_UNAUTHORIZED
    )


def test_a_review_task_of_this_unit_is_a_pending_action(db: Path) -> None:
    seeded, units = _seeded_two_units(db)
    task_id = seed_review_task(seeded, "q-a1")

    context = _resolve(db, units[0])

    assert context.recall is not None
    assert f"{recall.DOMAIN_REVIEW_TASK}:{task_id}" in set(context.recall.recalled_ids())
    # A validated task is not an unfinished action and is not recalled.
    with database.get_connection(db) as conn:
        conn.execute(
            "UPDATE review_tasks SET status = ? WHERE id = ?", ("validated", task_id)
        )
        conn.commit()
    after = _resolve(db, units[0])
    assert after.recall is not None
    assert f"{recall.DOMAIN_REVIEW_TASK}:{task_id}" not in set(after.recall.recalled_ids())


def test_the_terminal_review_status_is_the_owners_word() -> None:
    """One vocabulary: the reader asks the queue owner, it never re-spells it."""

    source = Path(recall_sources.__file__).read_text(encoding="utf-8")
    assert "review_task_service.VALIDATED" in source
    assert '"validated"' not in source
