"""D-20: binding sealed evidence to a goal is one decision, made under its lock.

Linking names exact sealed ObjectiveVersions and a document scope. Freshness,
the unchanged-replay answer, the product lifecycle guard and the write all belong
to one ``BEGIN IMMEDIATE`` transaction; anything else lets a concurrent writer
bind a version the reader had already judged current.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from threading import Event

import pytest

from app.services import goal_intent_service as intents
from app.services import goal_objective_service as service
from app.storage import database
from app.storage import goal_objective_repository as repository
from tests.test_goal_objective_model import candidate, db, goal, objective  # noqa: F401


def link(db_path, goal_id, ov, documents=("d1",)):
    return service.link_goal_objective_versions(
        goal_id, db_path=db_path,
        objective_version_ids=(ov["id"],), document_ids=tuple(documents),
    )


def goal_version_count(db_path, goal_id):
    with closing(database.get_connection(db_path)) as conn:
        return int(conn.execute(
            "SELECT COUNT(*) FROM goal_versions WHERE goal_id = ?", (goal_id,),
        ).fetchone()[0])


def test_an_archived_goal_cannot_adopt_a_sealed_version(db):
    created = intents.create_goal(db_path=db, name="归档目标", goal_kind="project")
    ov = objective(db)
    goal(db, ov, goal_id=created["id"], document_ids=["d1"])
    intents.change_lifecycle(created["id"], db_path=db, target_status="archived")

    with pytest.raises(intents.GoalError) as refusal:
        link(db, created["id"], ov)

    assert refusal.value.code == "GOAL_ARCHIVED"
    assert goal_version_count(db, created["id"]) == 1


def test_a_stale_version_cannot_be_bound_by_a_reader_that_raced_a_reprocess(db, monkeypatch):
    """The freshness answer and the binding happen under the same write lock."""
    created = intents.create_goal(db_path=db, name="并发目标", goal_kind="project")
    ov = objective(db)
    reached, released = Event(), Event()
    original = repository.version_set_transaction

    @contextmanager
    def gated(conn):
        reached.set()
        assert released.wait(10), "the test never released the write lock"
        with original(conn):
            yield

    monkeypatch.setattr(repository, "version_set_transaction", gated)

    def bind():
        return link(db, created["id"], ov)

    with closing(database.get_connection(db)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute(
            "UPDATE documents SET current_content_revision_id = 'r2' WHERE id = 'd1'"
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(bind)
            assert reached.wait(10), "linking never reached its write transaction"
            writer.execute("COMMIT")
            released.set()
            with pytest.raises(intents.GoalError) as refusal:
                pending.result()

    assert refusal.value.code == "OBJECTIVE_VERSION_STALE"
    assert goal_version_count(db, created["id"]) == 0
