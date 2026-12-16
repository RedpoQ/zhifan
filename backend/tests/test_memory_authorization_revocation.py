"""A14 #865: explicit per-scope authorization, sources and non-resurrecting revoke.

Covers the owner ruling recorded on #488/#865 and the E8 scenario:

* the same background can be authorized for one exact run scope, while the
  original thread's other content stays unauthorized (R2/R4);
* a grant is not inherited by another thread / another resolved scope;
* revocation stops future recall in a new session without deleting history,
  writing formal learning evidence, or letting a rebuild resurrect the source;
* unauthorized cross-scope rows stay invisible (three-state projection, no
  existence leak, no refusal counters on the wire).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent_memory as memory_api
from app.services.agent import (
    learning_context,
    memory_control,
    prompt,
    recall_projection as recall,
    recall_sources,
    wiring,
)
from app.storage import database
from tests.agent_support import make_services
from tests.support.memory_recall_fixtures import (
    OTHER_STEM,
    SHARED_STEM,
    Seeded,
    add_judgment_questions,
    answer_wrong,
    business_row_counts,
    init_recall_db,
    seed_document,
    seed_thread,
    stub_material_reader,
)

SNAPSHOT_AT = "2026-01-02T00:00:00+00:00"


@pytest.fixture()
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = init_recall_db(tmp_path)
    stub_material_reader(monkeypatch, db_path)
    return db_path


@pytest.fixture(autouse=True)
def _reset_wiring():
    wiring.reset()
    yield
    wiring.reset()


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(memory_api.router, prefix="/api")
    return TestClient(app)


def _resolve(
    db: Path,
    *,
    document_id: str,
    unit_id: str,
    study_thread_id: str | None = None,
) -> learning_context.LearningContext:
    return learning_context.resolve_learning_context(
        db_path=db,
        document_id=document_id,
        learning_unit_id=unit_id,
        study_thread_id=study_thread_id,
        snapshot_at=SNAPSHOT_AT,
    )


def _refs(context: learning_context.LearningContext) -> set[str]:
    assert context.recall is not None
    return set(context.recall.recalled_ids())


def test_explicit_grant_is_scoped_and_does_not_open_the_source_thread(
    db: Path,
) -> None:
    """E8: same background allowed in one scope; source thread still unauthorized."""

    source_units = seed_document(db, document_id="doc-1", unit_count=1)
    consumer_units = seed_document(db, document_id="doc-2", unit_count=1)
    seeded = Seeded(db_path=db, document_id="doc-1", unit_ids=source_units)
    add_judgment_questions(db, source_units[0], ("q-src",), stem=SHARED_STEM)
    answer_wrong(seeded, ("q-src",))
    seed_thread(
        db,
        thread_id="thr-src",
        unit_id=source_units[0],
        document_id="doc-1",
        next_action="原线程私下的下一步不应被授权带出",
    )
    seed_thread(
        db,
        thread_id="thr-b",
        unit_id=consumer_units[0],
        document_id="doc-2",
    )

    consumer = _resolve(db, document_id="doc-2", unit_id=consumer_units[0])
    source_ref = f"{recall.DOMAIN_WEAKNESS}:{seeded.weakness_ids['q-src']}"
    assert source_ref not in _refs(consumer)
    assert consumer.recall is not None and consumer.recall.state == recall.STATE_NONE
    assert "thr-src" not in str(consumer.recall.to_wire())

    granted = memory_control.grant_source(
        consumer, source_ref=source_ref, db_path=db
    )
    assert granted["action"] == memory_control.ACTION_GRANT
    assert granted["scopeKey"] == memory_control.canonical_scope_key(
        recall.scope_from_context(consumer, db_path=db)
    )

    after = _resolve(db, document_id="doc-2", unit_id=consumer_units[0])
    assert source_ref in _refs(after)
    candidate = next(
        item
        for item in after.recall.candidates
        if item.ref() == source_ref
    )
    assert candidate.authorized_by == "explicit_grant"
    assert candidate.verbatim_allowed is False
    wire = str(after.recall.to_wire())
    rendered = prompt.render_recall_section(after.recall.to_wire())
    # The granted background authorized one bounded record, never the source
    # thread or its unfinished action.
    for leak in ("thr-src", "原线程私下的下一步不应被授权带出"):
        assert leak not in wire
        assert leak not in rendered

    # A thread-bound scope in the same document does not inherit the grant.
    other_thread = _resolve(
        db,
        document_id="doc-2",
        unit_id=consumer_units[0],
        study_thread_id="thr-b",
    )
    assert source_ref not in _refs(other_thread)


def test_without_grant_cross_scope_is_none_and_does_not_leak_existence(
    db: Path,
) -> None:
    source_units = seed_document(db, document_id="doc-1", unit_count=1)
    consumer_units = seed_document(db, document_id="doc-2", unit_count=1)
    seeded = Seeded(db_path=db, document_id="doc-1", unit_ids=source_units)
    add_judgment_questions(db, source_units[0], ("q-other",), stem=OTHER_STEM)
    answer_wrong(seeded, ("q-other",))

    context = _resolve(db, document_id="doc-2", unit_id=consumer_units[0])
    projection = context.recall
    assert projection is not None
    assert projection.state == recall.STATE_NONE
    assert projection.candidates == ()
    wire = projection.to_wire()
    # Refusal counters are internal; the wire must not say "there is something
    # you may not see".
    assert "rejections" not in wire
    assert seeded.weakness_ids["q-other"] not in str(wire)
    rendered = prompt.render_recall_section(wire)
    assert prompt.RECALL_NONE_NOTE in rendered
    assert seeded.weakness_ids["q-other"] not in rendered


def test_revocation_stops_future_recall_without_deleting_history_or_evidence(
    db: Path,
) -> None:
    """E8: after revocation a new session recalls nothing; history stays intact."""

    units = seed_document(db, unit_count=1)
    seeded = Seeded(db_path=db, document_id="doc-1", unit_ids=units)
    add_judgment_questions(db, units[0], ("q-a",), stem=SHARED_STEM)
    answer_wrong(seeded, ("q-a",))
    weakness_ref = f"{recall.DOMAIN_WEAKNESS}:{seeded.weakness_ids['q-a']}"
    attempt_ref = f"{recall.DOMAIN_ATTEMPT}:{seeded.attempt_ids['q-a']}"

    before_context = _resolve(db, document_id="doc-1", unit_id=units[0])
    assert {weakness_ref, attempt_ref} <= _refs(before_context)
    before_counts = business_row_counts(db)
    with database.get_connection(db) as conn:
        weakness_before = dict(
            conn.execute(
                "SELECT * FROM weakness_items WHERE id = ?",
                (seeded.weakness_ids["q-a"],),
            ).fetchone()
        )
        attempt_before = dict(
            conn.execute(
                "SELECT * FROM answer_attempts WHERE id = ?",
                (seeded.attempt_ids["q-a"],),
            ).fetchone()
        )
        self_assessments_before = conn.execute(
            "SELECT COUNT(*) FROM attempt_self_assessments"
        ).fetchone()[0]

    for ref in (weakness_ref, attempt_ref):
        revoked = memory_control.revoke_source(source_ref=ref, db_path=db)
        assert revoked["action"] == memory_control.ACTION_REVOKE
        assert revoked["scopeKey"] == memory_control.GLOBAL_SCOPE

    # New thread / new resolved session and repeated rebuilds in the same
    # process/after fresh resolution all exclude the revoked sources.
    seed_thread(db, thread_id="thr-new", unit_id=units[0], next_action="新会话的下一步")
    for resolve in (
        lambda: _resolve(db, document_id="doc-1", unit_id=units[0]),
        lambda: _resolve(
            db,
            document_id="doc-1",
            unit_id=units[0],
            study_thread_id="thr-new",
        ),
    ):
        context = resolve()
        projection = context.recall
        assert projection is not None
        assert weakness_ref not in _refs(context)
        assert attempt_ref not in _refs(context)
        wire = str(projection.to_wire())
        rendered = prompt.render_recall_section(projection.to_wire())
        assert weakness_ref not in wire and weakness_ref not in rendered
        assert attempt_ref not in wire and attempt_ref not in rendered

    # The original history rows still exist byte-for-byte and no formal evidence
    # or capability judgement row was written by revocation/recall.
    with database.get_connection(db) as conn:
        weakness_after = dict(
            conn.execute(
                "SELECT * FROM weakness_items WHERE id = ?",
                (seeded.weakness_ids["q-a"],),
            ).fetchone()
        )
        attempt_after = dict(
            conn.execute(
                "SELECT * FROM answer_attempts WHERE id = ?",
                (seeded.attempt_ids["q-a"],),
            ).fetchone()
        )
        self_assessments_after = conn.execute(
            "SELECT COUNT(*) FROM attempt_self_assessments"
        ).fetchone()[0]
        control_count = conn.execute(
            "SELECT COUNT(*) FROM memory_recall_controls WHERE action = 'revoke'"
        ).fetchone()[0]
    assert weakness_after == weakness_before
    assert attempt_after == attempt_before
    assert self_assessments_after == self_assessments_before == 0
    assert control_count == 2
    after_counts = business_row_counts(db)
    for table in (
        "answer_attempts",
        "attempt_self_assessments",
        "weakness_items",
        "review_tasks",
        "study_thread_checkpoints",
    ):
        assert after_counts[table] == before_counts[table]

    # Revocation is sticky: an explicit grant cannot resurrect a revoked source.
    context = _resolve(db, document_id="doc-1", unit_id=units[0])
    with pytest.raises(learning_context.ContextScopeMismatch):
        memory_control.grant_source(context, source_ref=weakness_ref, db_path=db)


def test_memory_control_api_lists_grants_and_revokes(db: Path) -> None:
    units = seed_document(db, unit_count=1)
    seeded = Seeded(db_path=db, document_id="doc-1", unit_ids=units)
    add_judgment_questions(db, units[0], ("q-api",), stem=SHARED_STEM)
    answer_wrong(seeded, ("q-api",))
    source_ref = f"{recall.DOMAIN_WEAKNESS}:{seeded.weakness_ids['q-api']}"

    services, _store, _clock = make_services(db_path=db)
    wiring.configure(services)
    client = _client()
    params = {"documentId": "doc-1", "learningUnitId": units[0]}

    listed = client.get("/api/agent/memory/controls", params=params)
    assert listed.status_code == 200
    assert listed.json()["grants"] == []
    assert listed.json()["revocations"] == []

    granted = client.post(
        "/api/agent/memory/grant",
        json={**params, "sourceRef": source_ref},
    )
    assert granted.status_code == 200
    assert granted.json()["action"] == "grant"
    assert granted.json()["scopeKey"] == listed.json()["scopeKey"]

    repeated_grant = client.post(
        "/api/agent/memory/grant",
        json={**params, "sourceRef": source_ref},
    )
    assert repeated_grant.status_code == 200
    assert repeated_grant.json() == granted.json()

    after_grant = client.get("/api/agent/memory/controls", params=params)
    assert [item["sourceRef"] for item in after_grant.json()["grants"]] == [source_ref]

    scope = recall_sources.scope_from_context(
        _resolve(db, document_id="doc-1", unit_id=units[0]), db_path=db
    )
    granted_state = memory_control.read_control_state(scope, db_path=db)
    assert source_ref in granted_state.granted_refs
    assert source_ref not in granted_state.revoked_refs

    revoked = client.post(
        "/api/agent/memory/revoke", json={"sourceRef": source_ref}
    )
    assert revoked.status_code == 200
    assert revoked.json()["action"] == "revoke"
    assert revoked.json()["scopeKey"] == "*"

    repeated_revoke = client.post(
        "/api/agent/memory/revoke", json={"sourceRef": source_ref}
    )
    assert repeated_revoke.status_code == 200
    assert repeated_revoke.json() == revoked.json()

    after_revoke = client.get("/api/agent/memory/controls", params=params)
    assert [item["sourceRef"] for item in after_revoke.json()["revocations"]] == [
        source_ref
    ]
    assert after_revoke.json()["grants"] == []
    revoked_state = memory_control.read_control_state(scope, db_path=db)
    assert source_ref not in revoked_state.granted_refs
    assert source_ref in revoked_state.revoked_refs
    assert source_ref not in _refs(_resolve(db, document_id="doc-1", unit_id=units[0]))
    with database.get_connection(db) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM memory_recall_controls WHERE action = 'grant'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM memory_recall_controls WHERE action = 'revoke'"
        ).fetchone()[0] == 1


def test_memory_control_api_maps_scope_storage_error_to_source_unavailable(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    units = seed_document(db, unit_count=1)
    seeded = Seeded(db_path=db, document_id="doc-1", unit_ids=units)
    add_judgment_questions(db, units[0], ("q-api",), stem=SHARED_STEM)
    answer_wrong(seeded, ("q-api",))
    source_ref = f"{recall.DOMAIN_WEAKNESS}:{seeded.weakness_ids['q-api']}"

    services, _store, _clock = make_services(db_path=db)
    wiring.configure(services)
    client = _client()
    resolved = _resolve(db, document_id="doc-1", unit_id=units[0])

    def unavailable(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(
        learning_context, "resolve_learning_context", lambda **_kw: resolved
    )
    monkeypatch.setattr(recall_sources, "scope_from_context", unavailable)
    params = {"documentId": "doc-1", "learningUnitId": units[0]}

    listed = client.get("/api/agent/memory/controls", params=params)
    assert listed.status_code == 503
    assert listed.json()["detail"]["code"] == "SOURCE_UNAVAILABLE"

    granted = client.post(
        "/api/agent/memory/grant",
        json={**params, "sourceRef": source_ref},
    )
    assert granted.status_code == 503
    assert granted.json()["detail"]["code"] == "SOURCE_UNAVAILABLE"


@pytest.mark.parametrize(
    ("domain", "owner", "getter"),
    [
        (recall.DOMAIN_WEAKNESS, "storage_repositories", "get_weakness_item"),
        (recall.DOMAIN_ATTEMPT, "storage_repositories", "get_answer_attempt"),
        (recall.DOMAIN_REVIEW_TASK, "storage_repositories", "get_review_task"),
        (recall.DOMAIN_THREAD, "study_thread_repository", "get_thread"),
    ],
)
def test_grant_source_maps_source_existence_storage_error_to_source_unavailable(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
    domain: str,
    owner: str,
    getter: str,
) -> None:
    consumer_units = seed_document(db, document_id="doc-2", unit_count=1)
    context = _resolve(db, document_id="doc-2", unit_id=consumer_units[0])

    module = (
        recall_sources.storage_repositories
        if owner == "storage_repositories"
        else recall_sources.study_thread_repository
    )
    original = getattr(module, getter)

    def locked(conn, identifier, *args, **kwargs):
        if identifier == "missing":
            raise sqlite3.OperationalError("database is locked")
        return original(conn, identifier, *args, **kwargs)

    monkeypatch.setattr(module, getter, locked)

    with pytest.raises(learning_context.ContextSourceUnavailable) as raised:
        memory_control.grant_source(
            context, source_ref=f"{domain}:missing", db_path=db
        )
    assert raised.value.code == "SOURCE_UNAVAILABLE"


def test_memory_control_api_maps_grant_existence_storage_error_to_503(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_units = seed_document(db, document_id="doc-1", unit_count=1)
    consumer_units = seed_document(db, document_id="doc-2", unit_count=1)
    seeded = Seeded(db_path=db, document_id="doc-1", unit_ids=source_units)
    add_judgment_questions(db, source_units[0], ("q-api",), stem=SHARED_STEM)
    answer_wrong(seeded, ("q-api",))
    source_ref = f"{recall.DOMAIN_WEAKNESS}:{seeded.weakness_ids['q-api']}"

    services, _store, _clock = make_services(db_path=db)
    wiring.configure(services)
    client = _client()
    original = recall_sources.storage_repositories.get_weakness_item

    def locked(conn, identifier):
        if identifier == seeded.weakness_ids["q-api"]:
            raise sqlite3.OperationalError("database is locked")
        return original(conn, identifier)

    monkeypatch.setattr(recall_sources.storage_repositories, "get_weakness_item", locked)
    granted = client.post(
        "/api/agent/memory/grant",
        json={
            "documentId": "doc-2",
            "learningUnitId": consumer_units[0],
            "sourceRef": source_ref,
        },
    )
    assert granted.status_code == 503
    assert granted.json()["detail"]["code"] == "SOURCE_UNAVAILABLE"


def test_memory_control_rows_reject_update_and_delete(db: Path) -> None:
    memory_control.revoke_source(source_ref="weakness_items:w-1", db_path=db)

    with database.get_connection(db) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "UPDATE memory_recall_controls SET created_at = 'changed'"
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM memory_recall_controls")
        assert conn.execute(
            "SELECT COUNT(*) FROM memory_recall_controls"
        ).fetchone()[0] == 1
