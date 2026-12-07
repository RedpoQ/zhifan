"""0576: an artifact revision may only advance, and a saved revision is immutable.

``artifacts.revision`` is the compare-and-set token ``update_artifact`` now takes
as ``expected_revision``, and ``<id>@<revision>`` rows are the history a pinned
read returns. ``refresh_explainer`` is the only statement in the tree that writes
either of them, and 0012's ``CHECK (revision >= 1)`` was all the table said about
it. This step adds the refusals, no column and no row move:

* a saved revision cannot be updated or deleted;
* the live row's revision cannot jump (it advances by exactly one), because a
  jump would let one caller's expectation match a revision it never read.

The step is also checked the way the runner applies it: a database that stopped
before 0576 keeps its rows and picks the guards up on the next start.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.storage import database, migrations
from app.storage.migrations import m0576_artifact_revision_cas as step
from app.storage.migrations.m0012_artifacts import MIGRATION as artifacts_step

STEP = step.MIGRATION.version
TABLE = "artifacts"
LIVE_ID = "art_" + "a" * 32
SAVED_ID = f"{LIVE_ID}@1"
T = "2026-12-07T00:00:00+00:00"

GUARDS = (
    step.ARCHIVED_REVISION_UPDATE_GUARD,
    step.ARCHIVED_REVISION_DELETE_GUARD,
    step.REVISION_ADVANCE_GUARD,
)


@pytest.fixture()
def fresh_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    steps = tuple(item for item in migrations.registered() if item.version <= STEP)
    monkeypatch.setattr(migrations, "registered", lambda: steps)
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _conn(path: Path) -> sqlite3.Connection:
    return closing(database.get_connection(path))


def _insert(conn: sqlite3.Connection, *, artifact_id: str, revision: int = 1) -> None:
    conn.execute(
        f"""
        INSERT INTO {TABLE} (
          id, kind, title, renderer_kind, schema_version, catalog_version, raw,
          document_json, sources_json, ephemeral, revision, run_id,
          created_at, updated_at
        ) VALUES (?, 'lesson', '讲解', 'interactive_html', 1, 1, '原文', '{{}}',
                  '[]', 0, ?, NULL, ?, ?);
        """,
        (artifact_id, revision, T, T),
    )


def _triggers(path: Path) -> set[str]:
    with _conn(path) as conn:
        return {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = ?",
                (TABLE,),
            )
        }


def test_a_fresh_database_records_the_step_and_installs_the_guards(
    fresh_path: Path,
) -> None:
    with _conn(fresh_path) as conn:
        versions = [
            row["version"]
            for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")
        ]
        columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({TABLE})")}

    assert versions == list(migrations.baseline_and_steps())
    assert STEP in versions
    assert STEP > artifacts_step.version
    assert set(GUARDS) <= _triggers(fresh_path)
    # No column is added: 0012's revision is already the token.
    assert "revision" in columns


def test_a_saved_revision_cannot_be_rewritten_or_deleted(fresh_path: Path) -> None:
    with _conn(fresh_path) as conn:
        _insert(conn, artifact_id=LIVE_ID)
        _insert(conn, artifact_id=SAVED_ID)
        conn.commit()

        with pytest.raises(sqlite3.IntegrityError, match="saved artifact revision is immutable"):
            conn.execute(
                f"UPDATE {TABLE} SET document_json = '篡改' WHERE id = ?", (SAVED_ID,)
            )
        conn.rollback()

        with pytest.raises(sqlite3.IntegrityError, match="saved artifact revision is immutable"):
            conn.execute(f"UPDATE {TABLE} SET revision = 5 WHERE id = ?", (SAVED_ID,))
        conn.rollback()

        with pytest.raises(sqlite3.IntegrityError, match="saved artifact revision is immutable"):
            conn.execute(f"DELETE FROM {TABLE} WHERE id = ?", (SAVED_ID,))
        conn.rollback()

        rows = conn.execute(f"SELECT id, document_json, revision FROM {TABLE} ORDER BY id").fetchall()

    assert [tuple(row) for row in rows] == [(LIVE_ID, "{}", 1), (SAVED_ID, "{}", 1)]


def test_the_live_revision_advances_by_exactly_one(fresh_path: Path) -> None:
    with _conn(fresh_path) as conn:
        _insert(conn, artifact_id=LIVE_ID)
        conn.commit()

        # A jump would drop a revision a pinned read can still ask for.
        with pytest.raises(sqlite3.IntegrityError, match="advances by exactly one"):
            conn.execute(f"UPDATE {TABLE} SET revision = 3 WHERE id = ?", (LIVE_ID,))
        conn.rollback()

        # Standing still is not an advance either: the CAS token must move.
        with pytest.raises(sqlite3.IntegrityError, match="advances by exactly one"):
            conn.execute(f"UPDATE {TABLE} SET revision = 1 WHERE id = ?", (LIVE_ID,))
        conn.rollback()

        # Exactly one is what ``refresh_explainer`` writes.
        conn.execute(f"UPDATE {TABLE} SET revision = revision + 1 WHERE id = ?", (LIVE_ID,))
        conn.commit()
        assert conn.execute(
            f"SELECT revision FROM {TABLE} WHERE id = ?", (LIVE_ID,)
        ).fetchone()["revision"] == 2
        # A content-only write is not an advance and stays allowed.
        conn.execute(f"UPDATE {TABLE} SET title = '新标题' WHERE id = ?", (LIVE_ID,))
        conn.commit()


def test_a_pilot_database_before_0576_upgrades_and_keeps_its_rows(
    fresh_path: Path,
) -> None:
    """The way the runner upgrades a shipped install: start with the new step absent."""
    with _conn(fresh_path) as conn:
        _insert(conn, artifact_id=LIVE_ID)
        _insert(conn, artifact_id=SAVED_ID)
        for guard in GUARDS:
            conn.execute(f"DROP TRIGGER IF EXISTS {guard}")
        conn.execute("DELETE FROM schema_migrations WHERE version = ?", (STEP,))
        conn.commit()

    assert _triggers(fresh_path) == set()
    database.init_database(fresh_path)

    with _conn(fresh_path) as conn:
        versions = {
            row["version"] for row in conn.execute("SELECT version FROM schema_migrations")
        }
        rows = conn.execute(
            f"SELECT id, revision FROM {TABLE} ORDER BY id"
        ).fetchall()

    assert STEP in versions
    assert set(GUARDS) <= _triggers(fresh_path)
    # Nothing moved: the guards are installed around the existing history.
    assert [tuple(row) for row in rows] == [(LIVE_ID, 1), (SAVED_ID, 1)]


def test_repeated_init_keeps_the_ledger_row_and_the_guards(fresh_path: Path) -> None:
    database.init_database(fresh_path)
    database.init_database(fresh_path)

    with _conn(fresh_path) as conn:
        rows = conn.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE version = ?", (STEP,)
        ).fetchone()[0]

    assert rows == 1
    assert set(GUARDS) <= _triggers(fresh_path)
