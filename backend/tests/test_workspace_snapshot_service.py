"""Workspace snapshot: identity, revision CAS, degradation, read-only reads.

Contract: `DESKTOP_V1_CONTRACTS.md` §2.1, migration 0007.

Covered here: the first save generates the ``workspaceId`` (and later saves
through the client placeholder keep updating that one row), ``expectedRevision``
is a real compare-and-set, a stored row this build cannot read degrades to
``payload = null`` + ``resetRequired = true`` instead of raising, reads never
write or migrate, and a concurrent save has exactly one winner.
"""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.services import workspace_snapshot_service as service
from app.services.workspace_snapshot_service import (
    CURRENT_WORKSPACE_ALIAS,
    WorkspaceError,
    get_snapshot,
    save_snapshot,
)
from app.storage import database, migrations

LAYOUT = {
    "focusedPaneId": "pane_1",
    "layout": {"kind": "pane", "paneId": "pane_1"},
    "panes": [{"paneId": "pane_1", "tabs": [], "activeTabId": None}],
    "viewStates": {},
}


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _rows(db_path: Path) -> list[dict]:
    with closing(database.get_connection(db_path)) as conn:
        return [dict(row) for row in conn.execute("SELECT * FROM workspace_snapshots")]


def _save(db_path: Path, *, expected: int, payload: dict | None = None, workspace_id: str = CURRENT_WORKSPACE_ALIAS):
    return save_snapshot(
        workspace_id,
        expected_revision=expected,
        schema_version=service.SUPPORTED_SCHEMA_VERSION,
        payload=LAYOUT if payload is None else payload,
        db_path=db_path,
    )


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------


def test_migration_0007_registers_and_is_repeatable(db_path: Path) -> None:
    versions = [
        row["version"]
        for row in _rows_of(db_path, "SELECT version FROM schema_migrations ORDER BY version")
    ]

    assert versions == list(migrations.baseline_and_steps())
    assert "0007_workspace_snapshots" in versions
    assert "workspace_snapshots" in migrations.created_tables()

    database.init_database(db_path)
    database.init_database(db_path)

    assert [
        row["version"]
        for row in _rows_of(db_path, "SELECT version FROM schema_migrations ORDER BY version")
    ] == versions


def _rows_of(db_path: Path, sql: str) -> list[sqlite3.Row]:
    with closing(database.get_connection(db_path)) as conn:
        return conn.execute(sql).fetchall()


def test_table_holds_at_most_one_workspace(db_path: Path) -> None:
    """Two workspaces would make "the current workspace" ambiguous."""
    _save(db_path, expected=0)

    with closing(database.get_connection(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO workspace_snapshots (workspace_id, revision, schema_version,"
                " payload_json, updated_at) VALUES ('workspace_other', 1, 1, '{}', 't')"
            )


# ---------------------------------------------------------------------------
# Identity and revision
# ---------------------------------------------------------------------------


def test_first_save_generates_the_workspace_id(db_path: Path) -> None:
    assert get_snapshot(CURRENT_WORKSPACE_ALIAS, db_path=db_path) == {
        "workspaceId": CURRENT_WORKSPACE_ALIAS,
        "revision": 0,
        "schemaVersion": None,
        "payload": None,
        "resetRequired": False,
        "degradedReason": None,
        "updatedAt": None,
    }

    saved = _save(db_path, expected=0)

    assert saved["workspaceId"].startswith("workspace_")
    assert saved["workspaceId"] != CURRENT_WORKSPACE_ALIAS
    assert saved["revision"] == 1
    assert saved["resetRequired"] is False
    # The server owns identity: the client's placeholder is overwritten.
    assert saved["payload"]["workspaceId"] == saved["workspaceId"]
    assert saved["payload"]["revision"] == 1
    assert saved["payload"]["layout"] == LAYOUT["layout"]

    assert get_snapshot(saved["workspaceId"], db_path=db_path)["payload"] == saved["payload"]


def test_later_saves_through_the_placeholder_update_the_same_row(db_path: Path) -> None:
    first = _save(db_path, expected=0)
    second = _save(db_path, expected=1, payload={"viewStates": {"pane_1": {"scroll": 4}}})

    assert second["workspaceId"] == first["workspaceId"]
    assert second["revision"] == 2
    assert second["payload"]["viewStates"] == {"pane_1": {"scroll": 4}}
    assert len(_rows(db_path)) == 1


def test_stale_expected_revision_is_a_conflict_and_writes_nothing(db_path: Path) -> None:
    first = _save(db_path, expected=0)
    before = _rows(db_path)

    with pytest.raises(WorkspaceError) as raised:
        _save(db_path, expected=0)

    assert (raised.value.code, raised.value.status) == ("REVISION_CONFLICT", 409)
    assert raised.value.details == {"expectedRevision": 0, "currentRevision": 1}
    assert _rows(db_path) == before
    assert first["revision"] == 1


def test_saving_when_no_snapshot_exists_but_a_revision_is_expected_conflicts(
    db_path: Path,
) -> None:
    with pytest.raises(WorkspaceError) as raised:
        _save(db_path, expected=3)

    assert raised.value.code == "REVISION_CONFLICT"
    assert raised.value.details["currentRevision"] == 0
    assert _rows(db_path) == []


def test_an_unknown_id_on_an_empty_store_is_not_found_and_creates_nothing(
    db_path: Path,
) -> None:
    """A real id with no row is a stale client, not a request to start a workspace.

    The first save is the alias's job (``workspace_local``). Accepting any id on an
    empty store let a stale client from another install create "the" workspace
    under an id this one never issued, and the next aliased save then wrote into
    that same single row — two clients, one silent identity change (#576).
    """
    with pytest.raises(WorkspaceError) as raised:
        _save(db_path, expected=0, workspace_id="workspace_from_another_install")

    assert (raised.value.code, raised.value.status) == ("RESOURCE_NOT_FOUND", 404)
    assert _rows(db_path) == []
    # The store is still an empty store: the alias can start it afterwards.
    assert get_snapshot(CURRENT_WORKSPACE_ALIAS, db_path=db_path)["revision"] == 0


def test_unknown_workspace_id_never_creates_a_second_workspace(db_path: Path) -> None:
    saved = _save(db_path, expected=0)

    with pytest.raises(WorkspaceError) as raised:
        _save(db_path, expected=1, workspace_id="workspace_from_another_install")
    assert (raised.value.code, raised.value.status) == ("RESOURCE_NOT_FOUND", 404)

    with pytest.raises(WorkspaceError) as read_error:
        get_snapshot("workspace_from_another_install", db_path=db_path)
    assert read_error.value.code == "RESOURCE_NOT_FOUND"

    assert [row["workspace_id"] for row in _rows(db_path)] == [saved["workspaceId"]]


# ---------------------------------------------------------------------------
# Degradation
# ---------------------------------------------------------------------------


def test_unknown_schema_version_degrades_instead_of_raising(db_path: Path) -> None:
    saved = _save(db_path, expected=0)
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("UPDATE workspace_snapshots SET schema_version = 99")
        conn.commit()
    before = _rows(db_path)

    envelope = get_snapshot(saved["workspaceId"], db_path=db_path)

    assert envelope["payload"] is None
    assert envelope["resetRequired"] is True
    assert envelope["degradedReason"] == "unsupported-schema"
    # The row is left exactly as it was: resetting a layout is not a repair.
    assert _rows(db_path) == before


@pytest.mark.parametrize(
    ("stored", "reason"),
    [("{not json", "malformed-json"), ("[]", "not-an-object")],
)
def test_unreadable_payload_degrades(stored: str, reason: str) -> None:
    """Defensive path: the table's JSON check makes this unreachable through SQL.

    A damaged file, or a row written by a build without that check, still must
    not turn a broken layout into a broken page.
    """
    envelope = service._decode(
        {
            "workspace_id": "workspace_x",
            "revision": 4,
            "schema_version": 1,
            "payload_json": stored,
            "updated_at": "t",
        }
    )

    assert envelope["payload"] is None
    assert envelope["resetRequired"] is True
    assert envelope["degradedReason"] == reason
    assert (envelope["workspaceId"], envelope["revision"]) == ("workspace_x", 4)


def test_domain_data_is_untouched_by_a_degraded_snapshot(db_path: Path) -> None:
    from app.storage.repositories import insert_document

    with closing(database.get_connection(db_path)) as conn:
        insert_document(
            conn,
            id="doc-1",
            title="资料",
            file_name="a.pdf",
            file_path="/a.pdf",
            page_count=1,
            status="ready",
            created_at="t",
            updated_at="t",
        )
        conn.commit()

    saved = _save(db_path, expected=0)
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("UPDATE workspace_snapshots SET schema_version = 99")
        conn.commit()

    assert get_snapshot(saved["workspaceId"], db_path=db_path)["resetRequired"] is True
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 1


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"schema_version": 2}, "UNSUPPORTED_SCHEMA_VERSION"),
        ({"schema_version": 0}, "UNSUPPORTED_SCHEMA_VERSION"),
        ({"payload": ["not", "an", "object"]}, "INVALID_SNAPSHOT"),
        ({"expected_revision": -1}, "INVALID_EXPECTED_REVISION"),
    ],
)
def test_invalid_saves_are_refused_before_writing(db_path: Path, kwargs: dict, code: str) -> None:
    request = {
        "workspace_id": CURRENT_WORKSPACE_ALIAS,
        "expected_revision": 0,
        "schema_version": service.SUPPORTED_SCHEMA_VERSION,
        "payload": LAYOUT,
    }
    request.update(kwargs)

    with pytest.raises(WorkspaceError) as raised:
        save_snapshot(db_path=db_path, **request)

    assert raised.value.code == code
    assert _rows(db_path) == []


def test_oversized_payload_is_refused(db_path: Path) -> None:
    with pytest.raises(WorkspaceError) as raised:
        _save(db_path, expected=0, payload={"viewStates": {"pane_1": {"x": "a" * (service.MAX_PAYLOAD_BYTES)}}})

    assert raised.value.code == "INVALID_SNAPSHOT"
    assert raised.value.details["maxBytes"] == service.MAX_PAYLOAD_BYTES
    assert _rows(db_path) == []


# ---------------------------------------------------------------------------
# Concurrency and read-only reads
# ---------------------------------------------------------------------------


def test_concurrent_saves_have_exactly_one_winner(db_path: Path) -> None:
    saved = _save(db_path, expected=0)

    def attempt(scroll: int):
        return save_snapshot(
            saved["workspaceId"],
            expected_revision=1,
            schema_version=service.SUPPORTED_SCHEMA_VERSION,
            payload={"viewStates": {"pane_1": {"scroll": scroll}}},
            db_path=db_path,
        )

    def guarded(scroll: int):
        try:
            return attempt(scroll)
        except WorkspaceError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = [future.result() for future in [pool.submit(guarded, n) for n in range(4)]]

    winners = [result for result in results if isinstance(result, dict)]
    assert len(winners) == 1
    assert [result for result in results if result == "REVISION_CONFLICT"] != []
    assert _rows(db_path)[0]["revision"] == 2
    assert get_snapshot(saved["workspaceId"], db_path=db_path)["payload"]["viewStates"] == (
        winners[0]["payload"]["viewStates"]
    )


def test_concurrent_first_saves_create_one_workspace(db_path: Path) -> None:
    def first_save(_: int):
        try:
            return _save(db_path, expected=0)["workspaceId"]
        except WorkspaceError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = [future.result() for future in [pool.submit(first_save, n) for n in range(4)]]

    created = [result for result in results if isinstance(result, str) and result.startswith("workspace_")]
    assert len(created) == 1
    assert len(_rows(db_path)) == 1


def test_reads_never_create_or_write_the_database(db_path: Path) -> None:
    saved = _save(db_path, expected=0)
    before = db_path.read_bytes()

    assert get_snapshot(saved["workspaceId"], db_path=db_path)["revision"] == 1
    assert get_snapshot(CURRENT_WORKSPACE_ALIAS, db_path=db_path)["revision"] == 1

    assert db_path.read_bytes() == before

    missing = db_path.parent / "absent.sqlite3"
    with pytest.raises(sqlite3.OperationalError):
        get_snapshot(CURRENT_WORKSPACE_ALIAS, db_path=missing)
    assert not missing.exists()


def test_updated_at_moves_with_each_save(db_path: Path) -> None:
    first = _save(db_path, expected=0)
    second = _save(db_path, expected=1)

    assert first["updatedAt"] is not None
    assert second["updatedAt"] is not None
    assert datetime.fromisoformat(second["updatedAt"]).tzinfo is not None
    assert datetime.fromisoformat(first["updatedAt"]) <= datetime.now(UTC)
