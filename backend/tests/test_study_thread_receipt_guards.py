"""0574: a receipt that carries business data cannot be deleted, and its key
namespace is not the client's to take.

``study_thread_receipts`` began as the replay cache of one command (0020: "deleting
a receipt only loses the ability to replay"). Three things later moved their only
copy into ``result_json``: a practice pack version, the submit lock that keeps one
pack item from being answered twice, and one coach recommendation's acceptance.
A "clean up old receipts" pass would delete committed business data, and the table
had no ``BEFORE DELETE`` guard.

Scope (#553 §8 item 3, option A): add the guard and reserve the internal key
prefixes. The data stays where it is.

The boundary these tests pin:

* ``generate_structured_practice_pack`` / ``submit_practice_pack_item`` /
  ``accept_coach_recommendation`` receipts, and any receipt whose key carries a
  reserved prefix, are business data: ``DELETE`` is refused by SQLite itself;
* every other receipt is still a replay cache: deleting it costs a replay, so
  ``DELETE`` stays allowed;
* a client may not choose a reserved key, so it cannot collide with, or
  masquerade as, an internal receipt.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services import study_thread_practice_pack
from app.services import study_thread_service
from app.services.study_thread_common import StudyThreadError
from app.storage import database
from app.storage import study_thread_repository as repo

STEP = "0574_study_thread_receipt_guards"
TRIGGER = "study_thread_receipts_business_data_no_delete"
LEGACY_INDEX = "idx_study_thread_receipts_thread"
THREAD_COMMAND_INDEX = "idx_study_thread_receipts_thread_command"
T = "2026-01-01T00:00:00+00:00"
THREAD = "th-1"


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    # The route resolves the default database path, not a fixture argument.
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    return path


def _conn(db_path: Path):
    return closing(database.get_connection(db_path))


@pytest.fixture()
def conn(db_path: Path):
    with _conn(db_path) as connection:
        repo.insert_thread(
            connection,
            id=THREAD,
            title="实验报告汇报",
            problem_statement="把因果链讲清楚",
            revision=1,
            source_json=None,
            note_id=None,
            conversation_id=None,
            checkpoint_summary=None,
            next_action=None,
            created_at=T,
            updated_at=T,
        )
        yield connection
        connection.rollback()


def _receipt(
    conn: sqlite3.Connection,
    *,
    key: str,
    command: str,
    result: dict,
    fingerprint: str = "a" * 64,
    thread_id: str = THREAD,
) -> None:
    repo.insert_receipt(
        conn,
        idempotency_key=key,
        thread_id=thread_id,
        command=command,
        request_fingerprint=fingerprint,
        result_json=json.dumps(result),
        created_at=T,
    )


#: Every spelling the code actually writes for a receipt that is business data.
#: The two feedback commands come from the owning modules; the literals below are
#: pinned to those constants by
#: ``test_the_guard_covers_the_commands_the_services_actually_write``.
BUSINESS_RECEIPTS = (
    # legacy content-addressed pack version
    ("practice-pack:" + THREAD + ":" + "0" * 24, "generate_structured_practice_pack",
     {"pack": {"packId": "practice-pack-0"}, "threadId": THREAD, "unitId": "unit-1",
      "contentRevisionId": "rev-1"}),
    # regenerate version: the client key *is* the receipt key
    ("client-regenerate-1", "generate_structured_practice_pack",
     {"pack": {"packId": "practice-pack-1"}, "threadId": THREAD, "unitId": "unit-1",
      "contentRevisionId": "rev-1"}),
    # the submit lock of one pack item
    ("client-submit-1", "submit_practice_pack_item",
     {"status": "applied", "itemId": "item-1", "questionId": "q-1"}),
    # explain-step acceptance
    ("coach-recommendation:rec-1", "accept_coach_recommendation",
     {"status": "applied", "threadId": THREAD}),
    # practice acceptance *is* start_challenge, committed under the coach key
    ("coach-recommendation:rec-2", "start_challenge",
     {"status": "applied", "challenge": {"id": "ch-1"}, "thread": {"revision": 2}}),
)


# ---------------------------------------------------------------------------
# 1. a business receipt cannot be deleted
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("key,command,result", BUSINESS_RECEIPTS)
def test_deleting_a_receipt_that_carries_business_data_is_refused(
    conn: sqlite3.Connection, key: str, command: str, result: dict
) -> None:
    _receipt(conn, key=key, command=command, result=result)

    with pytest.raises(sqlite3.IntegrityError, match="business data"):
        conn.execute(
            "DELETE FROM study_thread_receipts WHERE idempotency_key = ?", (key,)
        )

    assert repo.find_receipt(conn, key) is not None


def test_a_cleanup_pass_stops_at_the_first_business_receipt(
    conn: sqlite3.Connection,
) -> None:
    """The shape of the accident: one `DELETE ... WHERE created_at < ?` over all rows."""
    for key, command, result in BUSINESS_RECEIPTS:
        _receipt(conn, key=key, command=command, result=result)

    with pytest.raises(sqlite3.IntegrityError, match="business data"):
        conn.execute(
            "DELETE FROM study_thread_receipts WHERE created_at <= ?", (T,)
        )

    assert conn.execute("SELECT COUNT(*) FROM study_thread_receipts;").fetchone()[0] == 5


def _seed_pack_source(db_path: Path) -> dict[str, str]:
    """One ready document chapter a pack can be generated from."""
    with _conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO documents
              (id, title, file_name, file_path, page_count, status,
               created_at, updated_at, current_content_revision_id)
            VALUES ('doc-1','实验报告','report.md','/tmp/report.md',1,'ready',
                    '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00','rev-1')
            """
        )
        conn.execute(
            """
            INSERT INTO learning_units
              (id, document_id, title, summary, key_points_json, difficulties_json,
               source_refs_json, content_revision_id, status, created_at, updated_at)
            VALUES ('unit-1','doc-1','图 3','摘要','[]','[]','[{"chunkId":"chunk-1"}]',
                    'rev-1','active','2026-01-01T00:00:00+00:00',
                    '2026-01-01T00:00:00+00:00')
            """
        )
        conn.execute(
            """
            INSERT INTO chunks
              (id, document_id, page_start, page_end, section, content,
               token_count, created_at)
            VALUES ('chunk-1','doc-1',1,1,'图 3','图 3 展示因果链',10,
                    '2026-01-01T00:00:00+00:00')
            """
        )
        conn.commit()
    return {
        "documentId": "doc-1",
        "learningUnitId": "unit-1",
        "chunkId": "chunk-1",
        "contentRevisionId": "rev-1",
    }


def test_the_only_copy_of_a_generated_pack_survives_a_cleanup_pass(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End to end: the pack lives only in its receipt, so a cleanup must not reach it."""
    from tests.test_study_thread_practice_pack import RAW_PACK

    monkeypatch.setattr(
        study_thread_service,
        "_pack_model_generation",
        lambda snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None: json.loads(
            json.dumps(RAW_PACK)
        ),
    )
    source = _seed_pack_source(db_path)
    thread = study_thread_service.create_thread(
        problem_statement="讲清图 3 的因果链",
        db_path=db_path,
        idempotency_key="create-1",
        source=source,
    )["bundle"]["thread"]
    generated = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    assert generated["status"] == "applied"
    pack_id = generated["pack"]["packId"]

    with _conn(db_path) as conn:
        with pytest.raises(sqlite3.IntegrityError, match="business data"):
            conn.execute("DELETE FROM study_thread_receipts;")

    fetched = study_thread_practice_pack.get_practice_pack(
        thread["id"], db_path=db_path
    )
    assert fetched["status"] == "ready"
    assert fetched["pack"]["packId"] == pack_id


def test_a_replay_only_receipt_stays_deletable(conn: sqlite3.Connection) -> None:
    """The 0020 contract still holds where it was true: a replay cache is not data."""
    for key, command in (
        ("client-create-1", "create_thread"),
        ("client-update-1", "update_thread"),
        ("client-checkpoint-1", "append_checkpoint"),
        ("client-challenge-1", "start_challenge"),
        ("client-submit-challenge-1", "submit_challenge"),
        ("client-objective-1", "seal_thread_objective"),
    ):
        _receipt(conn, key=key, command=command, result={"status": "applied"})

    for key, _ in (
        ("client-create-1", "create_thread"),
        ("client-update-1", "update_thread"),
        ("client-checkpoint-1", "append_checkpoint"),
        ("client-challenge-1", "start_challenge"),
        ("client-submit-challenge-1", "submit_challenge"),
        ("client-objective-1", "seal_thread_objective"),
    ):
        conn.execute(
            "DELETE FROM study_thread_receipts WHERE idempotency_key = ?", (key,)
        )
    assert conn.execute("SELECT COUNT(*) FROM study_thread_receipts;").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# 2. the guard covers the commands the services actually write
# ---------------------------------------------------------------------------


def test_the_guard_covers_the_commands_the_services_actually_write() -> None:
    """A rename in a service must break this test, not silently open a hole."""
    from app.services.study_thread_practice_pack import (
        PACK_COMMAND,
        SUBMIT_ITEM_COMMAND,
    )
    from app.services.study_thread_receipts import COACH_RECOMMENDATION_COMMAND
    from app.storage.migrations import m0574_study_thread_receipt_guards as m0574

    assert set(m0574.BUSINESS_COMMANDS) == {
        PACK_COMMAND,
        SUBMIT_ITEM_COMMAND,
        COACH_RECOMMENDATION_COMMAND,
    }


def test_the_reserved_prefixes_are_the_ones_the_internal_producers_use() -> None:
    from app.services.study_thread_coach_recommendation import receipt_key
    from app.services.study_thread_practice_pack import pack_receipt_key
    from app.services.study_thread_receipts import RESERVED_RECEIPT_PREFIXES

    assert set(RESERVED_RECEIPT_PREFIXES) == {"practice-pack:", "coach-recommendation:"}
    for key in (
        pack_receipt_key("thread-1", "0" * 64),
        receipt_key("rec-1"),
    ):
        assert key.startswith(tuple(RESERVED_RECEIPT_PREFIXES)), key


# ---------------------------------------------------------------------------
# 3. a client may not take a reserved key
# ---------------------------------------------------------------------------


def test_a_client_key_in_the_pack_namespace_is_rejected(db_path: Path) -> None:
    with pytest.raises(StudyThreadError) as excinfo:
        study_thread_service.create_thread(
            problem_statement="讲清图 3 的因果链",
            db_path=db_path,
            idempotency_key="practice-pack:th-1:" + "0" * 24,
        )
    assert excinfo.value.code == "INVALID_IDEMPOTENCY_KEY"


def test_the_shipped_client_key_shape_is_not_reserved(db_path: Path) -> None:
    """The web client mints ``practice-pack-<uuid>`` (hyphen), not the colon
    namespace, so the pack pane keeps working without a frontend change."""
    created = study_thread_service.create_thread(
        problem_statement="讲清图 3 的因果链",
        db_path=db_path,
        idempotency_key="practice-pack-2f8c1c60-0000-4000-8000-000000000000",
    )
    assert created["bundle"]["thread"]["id"]

def test_a_client_key_in_the_coach_namespace_is_rejected(db_path: Path) -> None:
    with pytest.raises(StudyThreadError) as excinfo:
        study_thread_service.create_thread(
            problem_statement="讲清图 3 的因果链",
            db_path=db_path,
            idempotency_key="coach-recommendation:rec-1",
        )
    assert excinfo.value.code == "INVALID_IDEMPOTENCY_KEY"


def test_the_create_route_refuses_a_reserved_key_and_writes_nothing(
    db_path: Path,
) -> None:
    app = FastAPI()
    from app.api import study_threads as study_threads_api

    app.include_router(study_threads_api.router, prefix="/api")
    client = TestClient(app)

    response = client.post(
        "/api/study-threads",
        json={
            "idempotencyKey": "coach-recommendation:rec-1",
            "problemStatement": "讲清图 3 的因果链",
        },
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "INVALID_IDEMPOTENCY_KEY"
    with _conn(db_path) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM study_thread_receipts;").fetchone()[0] == 0
        )


def test_the_internal_producer_may_write_its_own_reserved_key(db_path: Path) -> None:
    """The coach acceptance commits under ``coach-recommendation:<id>``; that is
    the one caller allowed into the namespace, and it must keep working."""
    from app.services import study_thread_challenge as challenge_service

    thread = study_thread_service.create_thread(
        problem_statement="讲清图 3 的因果链",
        db_path=db_path,
        idempotency_key="create-1",
    )["bundle"]["thread"]

    result = challenge_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="coach-recommendation:rec-1",
        expected_thread_revision=thread["revision"],
        mode="manual",
        prompt_body="用图 3 再讲一次因果链。",
        internal_receipt_key=True,
    )

    assert result["status"] == "applied"
    with _conn(db_path) as conn:
        assert repo.find_receipt(conn, "coach-recommendation:rec-1") is not None


def test_a_plain_client_key_is_still_accepted(db_path: Path) -> None:
    created = study_thread_service.create_thread(
        problem_statement="讲清图 3 的因果链",
        db_path=db_path,
        idempotency_key="practice:not-a-receipt-namespace",
    )
    assert created["bundle"]["thread"]["id"]


# ---------------------------------------------------------------------------
# 4. the migration, on both paths
# ---------------------------------------------------------------------------


def _triggers(conn: sqlite3.Connection) -> dict[str, str]:
    return {
        str(row["name"]): str(row["sql"])
        for row in conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'trigger'"
            " AND tbl_name = 'study_thread_receipts'"
        )
    }


def _indexes(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row["name"])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index'"
            " AND tbl_name = 'study_thread_receipts' AND sql IS NOT NULL"
        )
    }


def test_an_empty_database_gains_the_guard(db_path: Path) -> None:
    with _conn(db_path) as conn:
        triggers = _triggers(conn)
        indexes = _indexes(conn)
        ledger = [
            row["version"]
            for row in conn.execute("SELECT version FROM schema_migrations")
        ]

    assert STEP in ledger
    assert {"study_thread_receipts_no_update", TRIGGER} <= set(triggers)
    assert "DELETE" in triggers[TRIGGER].upper()
    assert THREAD_COMMAND_INDEX in indexes
    assert LEGACY_INDEX not in indexes


def test_a_database_that_already_has_receipts_gains_the_guard(db_path: Path) -> None:
    """Upgrade path: 800 committed receipts are present when the step runs."""
    with _conn(db_path) as conn:
        repo.insert_thread(
            conn,
            id=THREAD,
            title="实验报告汇报",
            problem_statement="把因果链讲清楚",
            revision=1,
            source_json=None,
            note_id=None,
            conversation_id=None,
            checkpoint_summary=None,
            next_action=None,
            created_at=T,
            updated_at=T,
        )
        for index in range(600):
            _receipt(
                conn,
                key=f"client-checkpoint-{index}",
                command="append_checkpoint",
                result={"status": "applied"},
            )
        for key, command, result in BUSINESS_RECEIPTS:
            _receipt(conn, key=key, command=command, result=result)
        # Roll the ledger back so the next start replays the step over live rows.
        conn.execute("DELETE FROM schema_migrations WHERE version = ?", (STEP,))
        conn.commit()

    database.init_database(db_path)

    with _conn(db_path) as conn:
        ledger = [
            row["version"]
            for row in conn.execute("SELECT version FROM schema_migrations")
        ]
        count = conn.execute("SELECT COUNT(*) FROM study_thread_receipts;").fetchone()[0]
        triggers = _triggers(conn)
        violations = list(conn.execute("PRAGMA foreign_key_check"))
        with pytest.raises(sqlite3.IntegrityError, match="business data"):
            conn.execute(
                "DELETE FROM study_thread_receipts WHERE command = ?",
                ("generate_structured_practice_pack",),
            )
        surviving = conn.execute(
            "SELECT COUNT(*) FROM study_thread_receipts"
            " WHERE command = 'generate_structured_practice_pack';"
        ).fetchone()[0]

    assert ledger.count(STEP) == 1
    assert count == 600 + len(BUSINESS_RECEIPTS)
    assert triggers[TRIGGER]  # applied over rows that existed before the step
    assert surviving == 2
    assert violations == []


def test_reapplying_the_step_is_a_no_op(db_path: Path) -> None:
    from app.storage.migrations import m0574_study_thread_receipt_guards as m0574

    with _conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        m0574.apply(conn)
        m0574.apply(conn)
        conn.commit()
        triggers = _triggers(conn)
        indexes = _indexes(conn)

    assert TRIGGER in triggers
    assert THREAD_COMMAND_INDEX in indexes


# ---------------------------------------------------------------------------
# 5. the queries actually use the index
# ---------------------------------------------------------------------------


def test_the_document_lookups_use_the_thread_command_index(db_path: Path) -> None:
    """``EXPLAIN QUERY PLAN`` for the two real lookups, 800 receipts on one thread.

    The queries are the ones in ``app/storage/study_thread_repository.py``. Both
    always constrain ``thread_id`` and ``command``, so both must seek on the
    composite index instead of filtering a thread's whole receipt log.
    """
    with _conn(db_path) as conn:
        repo.insert_thread(
            conn,
            id=THREAD,
            title="实验报告汇报",
            problem_statement="把因果链讲清楚",
            revision=1,
            source_json=None,
            note_id=None,
            conversation_id=None,
            checkpoint_summary=None,
            next_action=None,
            created_at=T,
            updated_at=T,
        )
        for index in range(400):
            _receipt(
                conn,
                key=f"client-checkpoint-{index}",
                command="append_checkpoint",
                result={"status": "applied"},
            )
        for index in range(100):
            _receipt(
                conn,
                key=f"practice-pack:{THREAD}:{index:024d}",
                command="generate_structured_practice_pack",
                result={
                    "pack": {"packId": f"practice-pack-{index}"},
                    "threadId": THREAD,
                    "unitId": "unit-1",
                    "contentRevisionId": "rev-1",
                },
            )
        for index in range(200):
            _receipt(
                conn,
                key=f"client-submit-{index}",
                command="submit_practice_pack_item",
                result={"status": "applied", "itemId": f"item-{index}"},
            )
        for index in range(100):
            _receipt(
                conn,
                key=f"coach-recommendation:rec-{index}",
                command="accept_coach_recommendation",
                result={"status": "applied"},
            )
        conn.commit()

    pack_query = """
        SELECT * FROM study_thread_receipts
         WHERE thread_id = ?
           AND command = ?
           AND json_extract(result_json, '$.pack') IS NOT NULL
           AND (
             (
               json_extract(result_json, '$.unitId') = ?
               AND json_extract(result_json, '$.contentRevisionId') = ?
             )
             OR (idempotency_key = ? AND request_fingerprint = ?)
           )
         ORDER BY rowid DESC
         LIMIT 1;
    """
    submission_query = """
        SELECT result_json FROM study_thread_receipts
         WHERE thread_id = ? AND command = 'submit_practice_pack_item'
           AND json_extract(result_json, '$.itemId') IN (?, ?, ?)
         ORDER BY rowid ASC;
    """

    with _conn(db_path) as conn:
        pack_plan = " ".join(
            str(row[3])
            for row in conn.execute(
                "EXPLAIN QUERY PLAN " + pack_query,
                (
                    THREAD,
                    "generate_structured_practice_pack",
                    "unit-1",
                    "rev-1",
                    f"practice-pack:{THREAD}:" + "0" * 24,
                    "a" * 64,
                ),
            )
        )
        submission_plan = " ".join(
            str(row[3])
            for row in conn.execute(
                "EXPLAIN QUERY PLAN " + submission_query,
                (THREAD, "item-0", "item-1", "item-2"),
            )
        )

    assert f"USING INDEX {THREAD_COMMAND_INDEX}" in pack_plan, pack_plan
    assert f"USING INDEX {THREAD_COMMAND_INDEX}" in submission_plan, submission_plan
