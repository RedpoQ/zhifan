"""Persistence primitives for sealed Goal/Objective definition sets.

The caller owns one immediate transaction. These primitives do not commit,
resolve live material, infer learner state, or select a latest Objective.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager


@contextmanager
def version_set_transaction(conn: sqlite3.Connection) -> Iterator[None]:
    if conn.in_transaction:
        raise ValueError("version sets require their own BEGIN IMMEDIATE transaction")
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _require_transaction(conn: sqlite3.Connection) -> None:
    if not conn.in_transaction:
        raise ValueError("version set write requires a transaction")


def _identity_version(
    conn: sqlite3.Connection, *, table: str, identity_column: str,
    identity_id: str, new_identity: bool, timestamp: str,
) -> int:
    _require_transaction(conn)
    if new_identity:
        conn.execute(f"INSERT INTO {table}(id, created_at) VALUES (?, ?)",
                     (identity_id, timestamp))
    elif conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (identity_id,)).fetchone() is None:
        raise ValueError(f"unknown {identity_column}: {identity_id}")
    version_table = "goal_versions" if table == "goals" else "objective_versions"
    row = conn.execute(
        f"SELECT COALESCE(MAX(version_no), 0) + 1 FROM {version_table} WHERE {identity_column} = ?",
        (identity_id,),
    ).fetchone()
    return int(row[0])


def insert_objective_version_set(
    conn: sqlite3.Connection, *, objective_id: str, version_id: str,
    new_identity: bool, action_text: str, content_text: str, condition_json: str,
    criterion_json: str, construct_family: str, grounding_snapshot_json: str,
    bindings: Sequence[tuple[str, str, str]], timestamp: str,
) -> None:
    version_no = _identity_version(
        conn, table="objectives", identity_column="objective_id",
        identity_id=objective_id, new_identity=new_identity, timestamp=timestamp,
    )
    conn.execute(
        """INSERT INTO objective_versions(
             id, objective_id, version_no, action_text, content_text,
             condition_json, criterion_json, construct_family,
             grounding_snapshot_json, created_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (version_id, objective_id, version_no, action_text, content_text,
         condition_json, criterion_json, construct_family, grounding_snapshot_json, timestamp),
    )
    conn.executemany(
        """INSERT INTO objective_learning_unit_bindings(
             objective_version_id, learning_unit_id, document_id, content_revision_id
           ) VALUES (?, ?, ?, ?)""",
        [(version_id, *binding) for binding in bindings],
    )
    conn.execute("UPDATE objective_versions SET sealed_at = ? WHERE id = ?",
                 (timestamp, version_id))


def insert_goal_version_set(
    conn: sqlite3.Connection, *, goal_id: str, version_id: str, new_identity: bool,
    outcome_text: str, mode: str, deadline: str | None, scope_json: str,
    bindings: Sequence[tuple[str, str]], timestamp: str,
) -> None:
    version_no = _identity_version(
        conn, table="goals", identity_column="goal_id",
        identity_id=goal_id, new_identity=new_identity, timestamp=timestamp,
    )
    conn.execute(
        """INSERT INTO goal_versions(
             id, goal_id, version_no, outcome_text, mode, deadline, scope_json, created_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (version_id, goal_id, version_no, outcome_text, mode, deadline, scope_json, timestamp),
    )
    conn.executemany(
        """INSERT INTO goal_objective_bindings(
             goal_version_id, objective_id, objective_version_id
           ) VALUES (?, ?, ?)""",
        [(version_id, *binding) for binding in bindings],
    )
    conn.execute("UPDATE goal_versions SET sealed_at = ? WHERE id = ?", (timestamp, version_id))


def get_goal_version(conn: sqlite3.Connection, version_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM goal_versions WHERE id = ? AND sealed_at IS NOT NULL", (version_id,),
    ).fetchone()


def get_objective_version(conn: sqlite3.Connection, version_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM objective_versions WHERE id = ? AND sealed_at IS NOT NULL", (version_id,),
    ).fetchone()


def list_goal_versions(conn: sqlite3.Connection, goal_id: str) -> list[sqlite3.Row]:
    return list(conn.execute(
        """SELECT * FROM goal_versions WHERE goal_id = ? AND sealed_at IS NOT NULL
           ORDER BY version_no""", (goal_id,),
    ))


def list_sealed_objective_versions(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Every sealed ObjectiveVersion, newest first (bounded by the caller)."""
    return list(conn.execute(
        """SELECT * FROM objective_versions WHERE sealed_at IS NOT NULL
           ORDER BY created_at DESC, rowid DESC""",
    ))


def list_objective_versions(conn: sqlite3.Connection, objective_id: str) -> list[sqlite3.Row]:
    return list(conn.execute(
        """SELECT * FROM objective_versions WHERE objective_id = ? AND sealed_at IS NOT NULL
           ORDER BY version_no""", (objective_id,),
    ))


def get_goal_bindings(conn: sqlite3.Connection, version_id: str) -> list[sqlite3.Row]:
    return list(conn.execute(
        """SELECT b.* FROM goal_objective_bindings b
           JOIN goal_versions v ON v.id = b.goal_version_id
           WHERE v.id = ? AND v.sealed_at IS NOT NULL ORDER BY b.objective_id""", (version_id,),
    ))


def get_objective_bindings(conn: sqlite3.Connection, version_id: str) -> list[sqlite3.Row]:
    return list(conn.execute(
        """SELECT b.* FROM objective_learning_unit_bindings b
           JOIN objective_versions v ON v.id = b.objective_version_id
           WHERE v.id = ? AND v.sealed_at IS NOT NULL ORDER BY b.learning_unit_id""", (version_id,),
    ))
