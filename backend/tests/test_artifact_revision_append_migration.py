"""0876: same-artifact append stays archived-only for OpenUI and lesson cards."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.storage import database, migrations
from app.storage.artifact_repository import refresh_explainer
from app.storage.migrations.m0578_state_invariants import MIGRATION as STATE_INVARIANTS
from app.storage.migrations.m0876_artifact_revision_append import MIGRATION

_ARTIFACT = """INSERT INTO artifacts
    (id, kind, title, renderer_kind, schema_version, catalog_version,
     raw, document_json, created_at, updated_at)
    VALUES (?, ?, 'title', ?, 1, 1, 'raw', '{"components":[]}', 't', 't')"""


def _path(tmp_path: Path) -> Path:
    return tmp_path / "index" / "zhifan.sqlite3"


def _append(conn: sqlite3.Connection, artifact_id: str, revision: int) -> None:
    assert refresh_explainer(
        conn,
        artifact_id=artifact_id,
        revision=revision,
        title="updated",
        document_json='{"components":[{"id":"q1","component":"shortAnswer"}]}',
        raw="updated",
        sources_json=None,
        updated_at="end",
    )


def test_openui_and_lesson_append_only_after_archiving(tmp_path: Path) -> None:
    path = _path(tmp_path)
    database.init_database(path)
    with closing(database.get_connection(path)) as conn:
        conn.execute(_ARTIFACT, ("card", "openui", "openui"))
        conn.execute(_ARTIFACT, ("lesson", "lesson", "lesson"))
        conn.execute(_ARTIFACT, ("no-archive", "openui", "openui"))
        conn.commit()

        for artifact_id in ("card", "lesson"):
            conn.execute("BEGIN IMMEDIATE")
            _append(conn, artifact_id, 1)
            conn.commit()

        assert [tuple(row) for row in conn.execute(
            "SELECT id, revision, raw FROM artifacts ORDER BY id"
        )] == [
            ("card", 2, "updated"),
            ("card@1", 1, "raw"),
            ("lesson", 2, "updated"),
            ("lesson@1", 1, "raw"),
            ("no-archive", 1, "raw"),
        ]

        with pytest.raises(sqlite3.IntegrityError, match="archived explainer refresh"):
            conn.execute("UPDATE artifacts SET revision = 2 WHERE id = 'no-archive'")
        with pytest.raises(sqlite3.IntegrityError, match="archived explainer refresh"):
            conn.execute("UPDATE artifacts SET title = 'changed' WHERE id = 'card'")
        with pytest.raises(sqlite3.IntegrityError, match="a saved artifact revision is immutable"):
            conn.execute("UPDATE artifacts SET title = 'changed' WHERE id = 'card@1'")
        with pytest.raises(sqlite3.IntegrityError, match="a saved artifact revision is immutable"):
            conn.execute("DELETE FROM artifacts WHERE id = 'card@1'")


def test_upgrade_replaces_only_the_renderer_kind_restriction(tmp_path: Path) -> None:
    path = _path(tmp_path)
    steps = migrations.registered()
    with pytest.MonkeyPatch.context() as legacy:
        legacy.setattr(
            migrations,
            "registered",
            lambda: tuple(step for step in steps if step.version < MIGRATION.version),
        )
        database.init_database(path)
    with closing(database.get_connection(path)) as conn:
        conn.execute(_ARTIFACT, ("card", "openui", "openui"))
        conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """INSERT INTO artifacts
                (id, kind, title, renderer_kind, schema_version, catalog_version,
                 raw, document_json, revision, created_at, updated_at)
                SELECT id || '@' || revision, kind, title, renderer_kind, schema_version,
                       catalog_version, raw, document_json, revision, created_at, updated_at
                  FROM artifacts WHERE id = 'card'"""
        )
        with pytest.raises(sqlite3.IntegrityError, match="archived explainer refresh"):
            conn.execute(
                """UPDATE artifacts SET revision = revision + 1, title = 'legacy-blocked'
                   WHERE id = 'card'"""
            )
        conn.rollback()
        assert STATE_INVARIANTS.version < MIGRATION.version

    database.init_database(path)

    with closing(database.get_connection(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _append(conn, "card", 1)
        conn.commit()
        assert [tuple(row) for row in conn.execute(
            "SELECT id, revision, raw FROM artifacts WHERE id IN ('card', 'card@1') ORDER BY id"
        )] == [("card", 2, "updated"), ("card@1", 1, "raw")]
        assert conn.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE version = ?", (MIGRATION.version,)
        ).fetchone()[0] == 1
