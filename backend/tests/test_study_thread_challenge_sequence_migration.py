"""0021: a pilot database that already ran 0020 keeps its data and gets an order.

The step is forward-only: databases created before the fix already recorded
``0020`` by checksum, so the new column cannot be added there. This test builds
exactly that state (a database at ``0020`` with challenge rows written under the
old ordering), then upgrades it and checks:

* every existing row is still there, with its content unchanged;
* the backfill numbers rows per thread in the **stable initial order**
  (``created_at`` then ``id``), never by physical row position;
* two rows sharing one timestamp — the flaky case — get distinct numbers;
* the unique index and guards reject a missing/duplicate/non-positive sequence;
* a fresh database is unaffected (0020 then 0021 in one start).
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.storage import database, migrations
from app.storage.migrations import m0021_study_thread_challenge_sequence as step

STEP = step.MIGRATION.version
TABLE = "study_thread_challenges"
T = "2026-01-01T00:00:00+00:00"
T_LATER = "2026-01-01T00:05:00+00:00"

#: Same-timestamp challenges whose ids deliberately sort the other way round, so
#: "stable initial order" (created_at, then id) is visible in the backfill.
LEGACY_ROWS = (
    ("ch-b", "rs-1", "rp-1", T),
    ("ch-a", "rs-2", "rp-2", T),
    ("ch-c", "rs-3", "rp-3", T_LATER),
)


@pytest.fixture()
def fresh_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _conn(path: Path) -> sqlite3.Connection:
    return closing(database.get_connection(path))


def _seed_thread_and_sessions(conn: sqlite3.Connection) -> None:
    """The minimum rows a challenge's foreign keys need."""
    from app.storage import review_session_repository as review_repo
    from app.storage import study_thread_repository as repo

    repo.insert_thread(
        conn,
        id="th-1",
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
    for session_id, prompt_id, stamp in (
        ("rs-1", "rp-1", T),
        ("rs-2", "rp-2", T),
        ("rs-3", "rp-3", T),
    ):
        review_repo.insert_session(
            conn,
            id=session_id,
            scope_kind="note",
            scope_json='{"noteId": "note-1"}',
            state="active",
            revision=1,
            activity_id=None,
            title="复查",
            idempotency_key=f"key-{session_id}",
            request_fingerprint="a" * 64,
            created_at=stamp,
            updated_at=stamp,
            started_at=stamp,
            ended_at=None,
        )
        review_repo.insert_prompt(
            conn,
            id=prompt_id,
            session_id=session_id,
            sequence=1,
            interaction="explain",
            body="用图 3 再讲一次因果链。",
            origin="user",
            origin_ref=None,
            dedupe_key=f"dedupe-{prompt_id}",
            request_fingerprint="b" * 64,
            created_at=stamp,
        )


def _demote_to_0020(path: Path) -> None:
    """Turn a current database into a pilot one that stopped at ``0020``.

    The pilot's schema is what the old code left behind: no ``sequence`` column,
    no sequence index/triggers, and a ledger row only up to ``0020``.
    """
    with _conn(path) as conn:
        conn.execute(f"DROP TRIGGER IF EXISTS {TABLE}_sequence_guard_insert")
        conn.execute(f"DROP TRIGGER IF EXISTS {TABLE}_sequence_guard_update")
        conn.execute(f"DROP INDEX IF EXISTS {step.SEQUENCE_INDEX}")
        conn.execute(f"ALTER TABLE {TABLE} DROP COLUMN sequence")
        conn.execute("DELETE FROM schema_migrations WHERE version = ?", (STEP,))
        conn.commit()


def test_a_pilot_database_at_0020_upgrades_without_losing_rows(fresh_path: Path) -> None:
    _demote_to_0020(fresh_path)

    with _conn(fresh_path) as conn:
        assert "sequence" not in {
            row[1] for row in conn.execute(f"PRAGMA table_info({TABLE})").fetchall()
        }
        _seed_thread_and_sessions(conn)
        for challenge_id, session_id, prompt_id, stamp in LEGACY_ROWS:
            conn.execute(
                f"""
                INSERT INTO {TABLE} (
                  id, thread_id, review_session_id, prompt_id, mode,
                  target_source_json, state, created_at, updated_at
                ) VALUES (?, 'th-1', ?, ?, 'manual', NULL, 'submitted', ?, ?);
                """,
                (challenge_id, session_id, prompt_id, stamp, stamp),
            )
        conn.commit()

    # A real restart: the same startup entry point upgrades the pilot database.
    database.init_database(fresh_path)

    with _conn(fresh_path) as conn:
        rows = conn.execute(
            f"SELECT id, review_session_id, prompt_id, mode, state, created_at"
            f" FROM {TABLE} ORDER BY sequence;"
        ).fetchall()
        numbered = conn.execute(
            f"SELECT id, sequence FROM {TABLE} ORDER BY sequence;"
        ).fetchall()
        versions = {
            row[0] for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
        }

    # Nothing lost, nothing rewritten: same ids, same content, same timestamps,
    # now read in the order the backfill assigned.
    assert [tuple(row) for row in rows] == [
        ("ch-a", "rs-2", "rp-2", "manual", "submitted", T),
        ("ch-b", "rs-1", "rp-1", "manual", "submitted", T),
        ("ch-c", "rs-3", "rp-3", "manual", "submitted", T_LATER),
    ]
    # Stable initial order: created_at first, then id — so the same timestamp pair
    # is numbered ch-a then ch-b even though it was inserted the other way round.
    assert [tuple(row) for row in numbered] == [
        ("ch-a", 1),
        ("ch-b", 2),
        ("ch-c", 3),
    ]
    assert "0020_study_threads" in versions
    assert STEP in versions


def test_the_sequence_really_orders_same_tick_challenges(fresh_path: Path) -> None:
    """After the upgrade the later insert wins even when timestamps tie."""
    from app.storage import study_thread_repository as repo

    with _conn(fresh_path) as conn:
        _seed_thread_and_sessions(conn)
        conn.commit()
        for challenge_id, session_id, prompt_id, stamp in LEGACY_ROWS:
            repo.insert_challenge(
                conn,
                id=challenge_id,
                thread_id="th-1",
                review_session_id=session_id,
                prompt_id=prompt_id,
                sequence=repo.next_challenge_sequence(conn, "th-1"),
                mode="manual",
                target_source_json=None,
                state="submitted",
                created_at=stamp,
                updated_at=stamp,
            )
        conn.commit()
        ordered = repo.list_challenges(conn, "th-1")

    assert [row["id"] for row in ordered] == ["ch-c", "ch-a", "ch-b"]
    assert [row["sequence"] for row in ordered] == [3, 2, 1]


def test_sequence_guards_and_unique_index(fresh_path: Path) -> None:
    with _conn(fresh_path) as conn:
        _seed_thread_and_sessions(conn)
        conn.commit()

        # Missing sequence: the old INSERT shape is refused, not silently allowed.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                f"""
                INSERT INTO {TABLE} (
                  id, thread_id, review_session_id, prompt_id, mode,
                  target_source_json, state, created_at, updated_at
                ) VALUES ('ch-x', 'th-1', 'rs-1', 'rp-1', 'manual', NULL, 'active', ?, ?);
                """,
                (T, T),
            )
        conn.rollback()

        with _conn(fresh_path) as conn:
            for challenge_id, session_id, prompt_id, stamp in (
                ("ch-1", "rs-1", "rp-1", T),
                ("ch-2", "rs-2", "rp-2", T),
            ):
                conn.execute(
                    f"""
                    INSERT INTO {TABLE} (
                      id, thread_id, review_session_id, prompt_id, sequence,
                      mode, target_source_json, state, created_at, updated_at
                    ) VALUES (?, 'th-1', ?, ?, ?, 'manual', NULL, 'submitted', ?, ?);
                    """,
                    (
                        challenge_id,
                        session_id,
                        prompt_id,
                        1 if challenge_id == "ch-1" else 2,
                        stamp,
                        stamp,
                    ),
                )
            conn.commit()

            # A duplicate order in the same thread is refused.
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    f"""
                    INSERT INTO {TABLE} (
                      id, thread_id, review_session_id, prompt_id, sequence,
                      mode, target_source_json, state, created_at, updated_at
                    ) VALUES ('ch-3', 'th-1', 'rs-3', 'rp-3', 1, 'manual', NULL,
                              'submitted', ?, ?);
                    """,
                    (T, T),
                )
            conn.rollback()

        with _conn(fresh_path) as conn:
            # A zero/negative order is a data error, not an ordering choice.
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    f"UPDATE {TABLE} SET sequence = 0 WHERE id = 'ch-1';"
                )
            conn.rollback()


def test_a_fresh_database_has_the_sequence_from_the_start(fresh_path: Path) -> None:
    with _conn(fresh_path) as conn:
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({TABLE})").fetchall()}
        indexes = {
            row[1] for row in conn.execute(f"PRAGMA index_list({TABLE})").fetchall()
        }
    assert "sequence" in columns
    assert step.SEQUENCE_INDEX in indexes
    # A fresh database runs both steps in one start, in version order.
    versions = [m.version for m in migrations.registered()]
    assert versions.index("0020_study_threads") < versions.index(STEP)
