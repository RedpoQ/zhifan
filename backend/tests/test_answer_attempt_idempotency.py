"""P0-D: answer-submission idempotency (D1-D8).

``POST /api/questions/{id}/answer`` used to create a new Attempt for every
retry, so one network retry became two learner facts (and two pieces of
supporting/counter evidence). The fix is a side table,
``answer_attempt_idempotency`` (migration ``0014``), that maps a client key to
the Attempt it already produced. It is a retry index, not a second fact source:
``answer_attempts`` still holds the submission and Evidence is still recomputed
from it by the learning-semantics services.

Scope of a key is ``(question_id, idempotency_key)`` — the resource the request
addresses, matching ``recall_submissions`` and ``review_validation_attempts``.
Absent key = older client = today's behaviour, unchanged.

Everything here runs on a temporary data root (``conftest.py`` also redirects
the session-wide root); the checked-out ``data/`` is never touched.
"""

from __future__ import annotations

import random
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from tests.model_support import JudgmentStubModel, use_stub_model
from fastapi.testclient import TestClient

from app.api import questions as questions_api
from app.main import app
from app.services.answer_service import (
    AnswerIdempotencyConflict,
    submission_fingerprint,
    submit_answer,
)
from app.storage import database, init_database
from app.storage.migrations import m0014_answer_attempt_idempotency as m0014

@pytest.fixture(autouse=True)
def _stub_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests are about persistence/answer flow, not model availability."""
    use_stub_model(monkeypatch, JudgmentStubModel())


client = TestClient(app)

STEP = "0014_answer_attempt_idempotency"
REPRO_ANSWER = "概念 A 与概念 B 是不同的理论框架"


@pytest.fixture(autouse=True)
def _patch_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)

    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_database(db_path)


def _db_path() -> Path:
    return database.get_default_database_path()


def _seed_question(
    *,
    db_path: Path | None = None,
    document_id: str = "doc-p0d",
) -> tuple[str, str, str]:
    """Seed document → chunk → learning unit → question; return ids."""
    from datetime import UTC, datetime

    from app.services.learning_unit_service import (
        generate_learning_units_for_document,
        save_learning_units,
    )
    from app.services.question_service import (
        generate_questions_for_learning_unit,
        save_questions,
    )
    from app.storage import insert_chunks, insert_document

    resolved = Path(db_path) if db_path is not None else _db_path()
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(resolved) as conn:
        insert_document(
            conn,
            id=document_id,
            title="P0-D 幂等文档",
            file_name="test.pdf",
            file_path="/tmp/test.pdf",
            page_count=3,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_chunks(
            conn,
            [
                {
                    "id": f"{document_id}-chunk-0001",
                    "document_id": document_id,
                    "page_start": 1,
                    "page_end": 1,
                    "section": "",
                    "content": "概念 A 是指某种特定的理论框架。它与概念 B 有重要区别。注意不要混淆两者。",
                    "token_count": 40,
                    "created_at": timestamp,
                },
            ],
        )
        conn.commit()

    units = generate_learning_units_for_document(document_id, db_path=resolved, chunks_per_unit=1)
    save_learning_units(document_id, units, db_path=resolved)
    unit_id = units[0].id
    questions = generate_questions_for_learning_unit(unit_id, db_path=resolved)
    save_questions(questions, db_path=resolved)
    return document_id, unit_id, questions[0].id


def _attempt_count(question_id: str, *, db_path: Path | None = None) -> int:
    resolved = Path(db_path) if db_path is not None else _db_path()
    with database.get_connection(resolved) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM answer_attempts WHERE question_id = ?;",
            (question_id,),
        ).fetchone()
    return int(row["n"])


def _mapping_rows(db_path: Path | None = None) -> list[dict[str, object]]:
    resolved = Path(db_path) if db_path is not None else _db_path()
    with database.get_connection(resolved) as conn:
        rows = conn.execute(
            "SELECT question_id, idempotency_key, attempt_id FROM answer_attempt_idempotency"
            " ORDER BY question_id, idempotency_key;"
        ).fetchall()
    return [dict(row) for row in rows]


def _ledger(db_path: Path | None = None) -> list[str]:
    resolved = Path(db_path) if db_path is not None else _db_path()
    with database.get_connection(resolved) as conn:
        return [
            row["version"]
            for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")
        ]


# ---------------------------------------------------------------------------
# D1 — same key, same content: one Attempt, second response equals the first
# ---------------------------------------------------------------------------


def test_d1_same_key_same_content_replays_original_response() -> None:
    _, _, question_id = _seed_question()
    payload = {"answer": REPRO_ANSWER, "idempotencyKey": "key-d1"}

    first = client.post(f"/api/questions/{question_id}/answer", json=payload)
    second = client.post(f"/api/questions/{question_id}/answer", json=payload)

    assert first.status_code == 200
    assert second.status_code == 200
    # Identical body: the retry is the original result, not a rebuilt guess.
    assert first.json() == second.json()
    assert _attempt_count(question_id) == 1
    assert _mapping_rows() == [
        {
            "question_id": question_id,
            "idempotency_key": "key-d1",
            "attempt_id": first.json()["attemptId"],
        }
    ]
    # Serving normal answers unchanged: the replayed attempt is the committed one.
    assert first.json()["attemptId"] == second.json()["attemptId"]


# ---------------------------------------------------------------------------
# D2 — same key, different content: 409, no new Attempt
# ---------------------------------------------------------------------------


def test_d2_same_key_different_content_conflicts() -> None:
    _, _, question_id = _seed_question()
    first = client.post(
        f"/api/questions/{question_id}/answer",
        json={"answer": REPRO_ANSWER, "idempotencyKey": "key-d2"},
    )
    assert first.status_code == 200

    second = client.post(
        f"/api/questions/{question_id}/answer",
        json={"answer": "完全不同的回答", "idempotencyKey": "key-d2"},
    )

    assert second.status_code == 409
    assert second.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert _attempt_count(question_id) == 1
    # Also holds below the API: the service is where the rule lives.
    with pytest.raises(AnswerIdempotencyConflict):
        submit_answer(
            question_id,
            "第三份回答",
            db_path=_db_path(),
            idempotency_key="key-d2",
        )
    assert _attempt_count(question_id) == 1


# ---------------------------------------------------------------------------
# D3 — no key (older client): behaviour identical to today
# ---------------------------------------------------------------------------


def test_d3_without_key_each_submission_is_a_new_attempt() -> None:
    _, _, question_id = _seed_question()
    payload = {"answer": REPRO_ANSWER}

    first = client.post(f"/api/questions/{question_id}/answer", json=payload)
    second = client.post(f"/api/questions/{question_id}/answer", json=payload)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["attemptId"] != second.json()["attemptId"]
    assert _attempt_count(question_id) == 2
    assert _mapping_rows() == []


def test_key_scope_is_per_question() -> None:
    """The same key string on two questions is two independent submissions."""
    _, _, first_question = _seed_question(document_id="doc-p0d-scope-a")
    _, _, second_question = _seed_question(document_id="doc-p0d-scope-b")

    for question_id in (first_question, second_question):
        response = client.post(
            f"/api/questions/{question_id}/answer",
            json={"answer": REPRO_ANSWER, "idempotencyKey": "shared-key"},
        )
        assert response.status_code == 200

    assert _attempt_count(first_question) == 1
    assert _attempt_count(second_question) == 1
    assert [row["question_id"] for row in _mapping_rows()] == [first_question, second_question]
    assert {row["idempotency_key"] for row in _mapping_rows()} == {"shared-key"}


def test_blank_key_is_rejected_instead_of_disabling_dedupe() -> None:
    _, _, question_id = _seed_question(document_id="doc-p0d-blank-key")

    for key in ("", "   "):
        response = client.post(
            f"/api/questions/{question_id}/answer",
            json={"answer": REPRO_ANSWER, "idempotencyKey": key},
        )
        assert response.status_code == 422

    assert _attempt_count(question_id) == 0
    assert _mapping_rows() == []


# ---------------------------------------------------------------------------
# D4 — concurrent identical retries: one Attempt, the other replays
# ---------------------------------------------------------------------------


def test_d4_concurrent_same_key_writes_one_attempt() -> None:
    _, _, question_id = _seed_question()
    db_path = _db_path()

    def submit() -> object:
        return submit_answer(
            question_id,
            REPRO_ANSWER,
            db_path=db_path,
            idempotency_key="key-d4",
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [future.result() for future in [pool.submit(submit), pool.submit(submit)]]

    assert all(result is not None for result in results)
    attempt_ids = {result.attempt_id for result in results if result is not None}
    assert len(attempt_ids) == 1, attempt_ids
    assert _attempt_count(question_id) == 1
    assert len(_mapping_rows()) == 1
    assert sorted(result.replayed for result in results if result is not None) == [False, True]


# ---------------------------------------------------------------------------
# D5 — committed but the response was lost: the retry does not write again
# ---------------------------------------------------------------------------


def test_d5_retry_after_lost_response_does_not_duplicate() -> None:
    _, _, question_id = _seed_question()
    payload = {"answer": REPRO_ANSWER, "idempotencyKey": "key-d5"}

    real_source_refs = questions_api._question_source_refs
    calls = {"n": 0}

    def flaky_source_refs(question: object) -> object:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("response serialization failed")
        return real_source_refs(question)

    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(questions_api, "_question_source_refs", flaky_source_refs)
        lossy_client = TestClient(app, raise_server_exceptions=False)
        # The transaction committed; only the response was lost.
        failed = lossy_client.post(f"/api/questions/{question_id}/answer", json=payload)
        assert failed.status_code == 500
        assert _attempt_count(question_id) == 1

        committed_attempt_id = client.post(
            f"/api/questions/{question_id}/answer", json=payload
        ).json()["attemptId"]
    finally:
        monkeypatch.undo()

    assert _attempt_count(question_id) == 1
    assert _mapping_rows()[0]["attempt_id"] == committed_attempt_id


# ---------------------------------------------------------------------------
# Schema: migration 0014 shape, FK/one-to-one integrity (D8), no backfill (D6)
# ---------------------------------------------------------------------------


def test_migration_0014_creates_side_table_under_version_ledger() -> None:
    db_path = _db_path()
    with database.get_connection(db_path) as conn:
        table = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'answer_attempt_idempotency';"
        ).fetchone()
        assert table is not None
        ddl = " ".join(str(table["sql"]).split())
        assert "PRIMARY KEY(question_id, idempotency_key)" in ddl
        assert "attempt_id TEXT NOT NULL UNIQUE" in ddl
        assert "REFERENCES answer_attempts(id)" in ddl

        columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(answer_attempt_idempotency);")
        }
        assert columns == {
            "question_id",
            "idempotency_key",
            "request_fingerprint",
            "attempt_id",
            "created_at",
        }

        assert STEP in _ledger(db_path)
        assert _ledger(db_path).count(STEP) == 1
        # The step declares exactly the table it creates (schema tests use TABLES).
        assert m0014.TABLES == ("answer_attempt_idempotency",)


def test_d8_foreign_key_and_one_to_one_integrity() -> None:
    _, _, question_id = _seed_question(document_id="doc-p0d-fk")
    _, _, other_question_id = _seed_question(document_id="doc-p0d-fk-other")
    db_path = _db_path()
    submit_answer(question_id, REPRO_ANSWER, db_path=db_path)
    with database.get_connection(db_path) as conn:
        attempt_id = conn.execute(
            "SELECT id FROM answer_attempts WHERE question_id = ?;", (question_id,)
        ).fetchone()["id"]

    def insert(**overrides: str) -> None:
        with database.get_connection(db_path) as conn:
            assert conn.execute("PRAGMA foreign_keys;").fetchone()[0] == 1
            conn.execute(
                "INSERT INTO answer_attempt_idempotency (question_id, idempotency_key,"
                " request_fingerprint, attempt_id, created_at) VALUES (?, ?, ?, ?, ?);",
                (
                    overrides.get("question_id", question_id),
                    overrides.get("idempotency_key", "key-d8"),
                    "fingerprint",
                    overrides.get("attempt_id", attempt_id),
                    "2026-11-09T00:00:00+00:00",
                ),
            )
            conn.commit()

    # A mapping must point at an Attempt that exists.
    with pytest.raises(sqlite3.IntegrityError):
        insert(attempt_id="attempt-does-not-exist")

    # One Attempt has at most one mapping (UNIQUE attempt_id).
    insert()
    with pytest.raises(sqlite3.IntegrityError):
        insert(idempotency_key="key-d8-second")

    # And the mapped Attempt must belong to the mapping's question.
    with pytest.raises(sqlite3.IntegrityError):
        insert(question_id=other_question_id, idempotency_key="key-d8-cross")

    # Recorded mappings are immutable.
    with pytest.raises(sqlite3.IntegrityError):
        with database.get_connection(db_path) as conn:
            conn.execute(
                "UPDATE answer_attempt_idempotency SET attempt_id = 'other' WHERE idempotency_key = 'key-d8';"
            )

    assert _mapping_rows() == [
        {"question_id": question_id, "idempotency_key": "key-d8", "attempt_id": attempt_id}
    ]


# ---------------------------------------------------------------------------
# D6 — upgrading a database that already has Attempts
# ---------------------------------------------------------------------------


def _install_pre_0014_database(db_path: Path) -> None:
    """Create a database the way a build *before* this step left it."""
    from app.storage import migrations

    pre_step = tuple(
        migration for migration in migrations.registered() if migration.version < STEP
    )
    original = migrations.registered
    migrations.registered = lambda: pre_step
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        init_database(db_path)
    finally:
        migrations.registered = original


def test_d6_upgrade_of_existing_database_keeps_history_unmapped(tmp_path: Path) -> None:
    from app.storage import migrations

    db_path = tmp_path / "legacy" / "index" / "zhifan.sqlite3"
    _install_pre_0014_database(db_path)
    assert STEP not in _ledger(db_path)

    document_id, _, question_id = _seed_question(db_path=db_path, document_id="doc-p0d-legacy")
    # The historical Attempt is written the way a build *without* this step wrote
    # it - the fact row directly, with no retry key, and before any later column
    # (0019's evidence_type) existed in this file.
    from app.storage.repositories import insert_answer_attempt

    legacy_attempt_id = "attempt-legacy-d6"
    with database.get_connection(db_path) as conn:
        insert_answer_attempt(
            conn,
            id=legacy_attempt_id,
            question_id=question_id,
            user_answer=REPRO_ANSWER,
            result="correct",
            missing_points_json="[]",
            error_reason="",
            source_refs_json="[]",
            created_at="2026-01-01T00:00:00+00:00",
        )
        conn.commit()
    assert _attempt_count(question_id, db_path=db_path) == 1
    with database.get_connection(db_path) as conn:
        legacy_row = dict(
            conn.execute(
                "SELECT * FROM answer_attempts WHERE id = ?;", (legacy_attempt_id,)
            ).fetchone()
        )

    # Upgrade the same file the upgrade path takes: init_database on an existing DB.
    init_database(db_path)

    assert _ledger(db_path) == list(migrations.baseline_and_steps())
    assert _ledger(db_path).count(STEP) == 1
    # No backfill: the historical Attempt predates keys, so it stays unmapped...
    assert _mapping_rows(db_path=db_path) == []
    # ...and is otherwise untouched.
    assert _attempt_count(question_id, db_path=db_path) == 1
    with database.get_connection(db_path) as conn:
        assert dict(
            conn.execute("SELECT * FROM answer_attempts WHERE id = ?;", (legacy_attempt_id,)).fetchone()
        ) == legacy_row

    # A keyed submission on the upgraded database works and maps only itself.
    fresh = submit_answer(
        question_id, REPRO_ANSWER, db_path=db_path, idempotency_key="key-d6"
    )
    assert fresh is not None and fresh.replayed is False
    assert _attempt_count(question_id, db_path=db_path) == 2
    assert _mapping_rows(db_path=db_path) == [
        {"question_id": question_id, "idempotency_key": "key-d6", "attempt_id": fresh.attempt_id}
    ]

    # Applying the step twice is prevented by the ledger, not by re-running DDL.
    init_database(db_path)
    assert _ledger(db_path).count(STEP) == 1


# ---------------------------------------------------------------------------
# D7 — historical Attempts keep being read and re-interpreted the same way
# ---------------------------------------------------------------------------


def test_d7_legacy_attempt_reading_and_evidence_unchanged() -> None:
    from app.services import recall_service
    from app.services.evidence_interpretation_service import interpret_attempt

    document_id, _, question_id = _seed_question(document_id="doc-p0d-legacy-read")
    db_path = _db_path()
    legacy = submit_answer(question_id, REPRO_ANSWER, db_path=db_path)
    assert legacy is not None

    def interpret(attempt_id: str) -> dict:
        with database.get_connection(db_path) as conn:
            attempt = dict(
                conn.execute("SELECT * FROM answer_attempts WHERE id = ?;", (attempt_id,)).fetchone()
            )
            question = dict(
                conn.execute("SELECT * FROM questions WHERE id = ?;", (question_id,)).fetchone()
            )
        return interpret_attempt(objective=None, question=question, attempt=attempt)

    before = interpret(legacy.attempt_id)
    history_before = recall_service.list_history(document_id, db_path=db_path)
    assert [item["attemptId"] for item in history_before["attempts"]] == [legacy.attempt_id]
    legacy_summary = history_before["attempts"][0]

    # A keyed submission after the fact does not change how the old Attempt reads.
    keyed = submit_answer(question_id, REPRO_ANSWER, db_path=db_path, idempotency_key="key-d7")
    assert keyed is not None and keyed.attempt_id != legacy.attempt_id

    assert interpret(legacy.attempt_id) == before
    history_after = recall_service.list_history(document_id, db_path=db_path)
    # Newest first; equal timestamps fall back to insertion order (rowid).
    assert [item["attemptId"] for item in history_after["attempts"]] == [
        keyed.attempt_id,
        legacy.attempt_id,
    ]
    assert history_after["attempts"][1] == legacy_summary


# ---------------------------------------------------------------------------
# R4 — fingerprint composition (which request fields define "the same request")
# ---------------------------------------------------------------------------


def test_fingerprint_covers_answer_payload_and_action_only() -> None:
    from app.services.answer_service import submission_fingerprint

    base = submission_fingerprint("答", {"text": "答"})
    assert base == submission_fingerprint("  答 ", {"text": "答"})  # whitespace-normalised
    assert base != submission_fingerprint("另一份", {"text": "答"})
    assert base != submission_fingerprint("答", {"text": "答"}, action="skip")
    assert base != submission_fingerprint("答", {"text": "答", "extra": 1})
    assert len(base) == 64


# ---------------------------------------------------------------------------
# R3 — the mapping and its Attempt are one transaction
# ---------------------------------------------------------------------------


def test_r3_mapping_failure_rolls_the_attempt_back(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import answer_service

    _, _, question_id = _seed_question(document_id="doc-p0d-atomic")
    db_path = _db_path()

    real_insert = answer_service.insert_answer_attempt_idempotency

    def explode(*args: object, **kwargs: object) -> None:
        raise sqlite3.IntegrityError("idempotency mapping write failed")

    monkeypatch.setattr(answer_service, "insert_answer_attempt_idempotency", explode)
    with pytest.raises(sqlite3.IntegrityError):
        submit_answer(question_id, REPRO_ANSWER, db_path=db_path, idempotency_key="key-r3")

    # No orphan Attempt, no orphan mapping, and nothing to replay.
    assert _attempt_count(question_id, db_path=db_path) == 0
    assert _mapping_rows(db_path=db_path) == []

    monkeypatch.setattr(answer_service, "insert_answer_attempt_idempotency", real_insert)

    committed = submit_answer(question_id, REPRO_ANSWER, db_path=db_path, idempotency_key="key-r3")
    assert committed is not None and committed.replayed is False
    assert _attempt_count(question_id) == 1
    assert len(_mapping_rows()) == 1



PROPERTY_SEED = 20261211

FINGERPRINT_ORDER_SEED = PROPERTY_SEED + 3

ANSWER_TEXTS = (
    "答",
    "  答  ",
    "答 案",
    "答  案",
    "分层\n架构",
    "🙂 emoji",
)


def _fail(property_name: str, case: object, *, seed: int = PROPERTY_SEED) -> None:
    """Raise with the seed that reproduces *case*, not the module default."""

    raise AssertionError(
        f"property {property_name} violated · seed={seed} · case={case!r}"
    )


def _shuffled(value: object, rng: random.Random) -> object:
    """The same JSON value with every dict's keys inserted in random order."""

    if isinstance(value, dict):
        items = list(value.items())
        rng.shuffle(items)
        return {key: _shuffled(item, rng) for key, item in items}
    if isinstance(value, list):
        return [_shuffled(item, rng) for item in value]
    return value


def _payload_cases(count: int = 40) -> list[dict]:
    """Nested payloads, including lists of dicts, so ``sort_keys`` is exercised."""

    rng = random.Random(PROPERTY_SEED)
    cases = []
    for case_index in range(1, count + 1):
        payload: dict = {}
        for key in rng.sample(("text", "kind", "options", "meta", "nested", "z"), rng.randint(1, 5)):
            if key == "options":
                payload[key] = [
                    {"key": chr(ord("A") + index), "nested": {"b": index, "a": index + 1}}
                    for index in range(rng.randint(1, 3))
                ]
            elif key in ("meta", "nested"):
                payload[key] = {"beta": rng.randint(0, 9), "alpha": {"y": "值", "x": [1, 2]}}
            else:
                payload[key] = rng.choice(ANSWER_TEXTS)
        cases.append({"caseIndex": case_index, "payload": payload})
    return cases


def test_fingerprint_ignores_dict_key_order_and_is_stable() -> None:
    """Key order never changes the hash, and recomputation is byte-stable."""

    rng = random.Random(FINGERPRINT_ORDER_SEED)
    for case in _payload_cases():
        payload = case["payload"]
        answer = rng.choice(ANSWER_TEXTS).strip()
        reference = submission_fingerprint(answer, payload)
        if len(reference) != 64:
            _fail(
                "fingerprint is a sha256 hex digest",
                {**case, "fingerprint": reference},
                seed=FINGERPRINT_ORDER_SEED,
            )
        for _ in range(3):
            if submission_fingerprint(answer, _shuffled(payload, rng)) != reference:
                _fail(
                    "payload key order does not change the fingerprint",
                    case,
                    seed=FINGERPRINT_ORDER_SEED,
                )
        if submission_fingerprint(answer, _shuffled(payload, rng)) != submission_fingerprint(
            answer, _shuffled(payload, rng)
        ):
            _fail("recomputation is stable", case, seed=FINGERPRINT_ORDER_SEED)


def test_fingerprint_separates_the_semantic_boundaries_it_names() -> None:
    """Each switch is its own submission; only the documented pairs collide."""

    answer = "分层架构的依赖方向"
    for case in _payload_cases(count=20):
        generated = case["payload"]
        variants = {
            "base": {"answer": answer, "answer_payload": generated},
            "same-payload-reordered": {
                "answer": answer,
                "answer_payload": _shuffled(generated, random.Random(PROPERTY_SEED)),
            },
            "trailing-space": {"answer": "  " + answer + "  ", "answer_payload": generated},
            "hint": {"answer": answer, "answer_payload": generated, "hint_used": True},
            "hint-false": {"answer": answer, "answer_payload": generated, "hint_used": False},
            "skip": {"answer": answer, "answer_payload": generated, "action": "skip"},
            "self-report": {
                "answer": answer,
                "answer_payload": generated,
                "action": "self_report",
            },
            "answer-action": {"answer": answer, "answer_payload": generated, "action": "answer"},
            "review-context": {
                "answer": answer,
                "answer_payload": generated,
                "review_context": {"cardId": "card-1", "dueAt": "2026-12-11T00:00:00+00:00"},
            },
            "review-context-reordered": {
                "answer": answer,
                "answer_payload": generated,
                "review_context": {"dueAt": "2026-12-11T00:00:00+00:00", "cardId": "card-1"},
            },
            "review-context-empty": {
                "answer": answer,
                "answer_payload": generated,
                "review_context": {},
            },
            "internal-whitespace": {"answer": "分层  架构的依赖方向", "answer_payload": generated},
        }
        fingerprints = {
            label: submission_fingerprint(**kwargs) for label, kwargs in variants.items()
        }
        same_groups = (
            ("base", "same-payload-reordered"),
            ("base", "trailing-space"),
            ("base", "hint-false"),
            ("base", "answer-action"),
            ("review-context", "review-context-reordered"),
        )
        for left, right in same_groups:
            if fingerprints[left] != fingerprints[right]:
                _fail(
                    "equivalent submissions share one fingerprint",
                    {**case, "left": left, "right": right},
                )
        distinct = (
            "base", "hint", "skip", "self-report", "review-context",
            "review-context-empty", "internal-whitespace",
        )
        seen: dict[str, str] = {}
        for label in distinct:
            other = seen.get(fingerprints[label])
            if other is not None:
                _fail("different submissions collide", {**case, "left": other, "right": label})
            seen[fingerprints[label]] = label
