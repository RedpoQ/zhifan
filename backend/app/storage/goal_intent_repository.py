"""Storage primitives for product goals, intent versions, phases, plans and tasks.

Ownership (DESKTOP_V1_CONTRACTS §4, plan §5.1/§5.2): this module owns the row-level
writes and reads for ``goal_intent_versions``, ``goal_lifecycle_events``,
``goal_completion_confirmations``, ``goal_capabilities``, ``goal_phases``,
``plan_revisions`` and ``plan_tasks``.

Like every other module in ``app/storage`` it receives an open connection and
never commits, rolls back, or opens one of its own (G8), and it never imports
``app.services`` (G1).

Two deliberate boundaries:

* These primitives do not decide business rules (which intent field change needs
  a new version, which lifecycle transition is allowed, which task status may
  follow another). That is ``app/services/goal_intent_service.py``.
* The strict Slice-1A model (``goals``/``goal_versions``/``objective_versions``)
  is not written from here. ``insert_goal`` only creates the stable identity row;
  the strict service keeps owning every sealed snapshot.

Read helpers return the newest row ("current") instead of a mutable pointer
column: current intent = highest ``version_no``, current lifecycle status = last
event, current plan = highest ``revision_no``, current completion confirmation =
highest ``confirmation_no``. History therefore cannot disagree with a cache.
"""
from __future__ import annotations

import sqlite3


# ---------------------------------------------------------------------------
# Goal identity
# ---------------------------------------------------------------------------


def insert_goal(conn: sqlite3.Connection, *, id: str, created_at: str) -> None:
    conn.execute(
        "INSERT INTO goals (id, created_at) VALUES (?, ?);", (id, created_at)
    )


def get_goal(conn: sqlite3.Connection, goal_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM goals WHERE id = ?;", (goal_id,)).fetchone()


def list_goal_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(conn.execute("SELECT * FROM goals ORDER BY created_at, rowid;").fetchall())


# ---------------------------------------------------------------------------
# Intent versions
# ---------------------------------------------------------------------------


def insert_intent_version(
    conn: sqlite3.Connection,
    *,
    id: str,
    goal_id: str,
    version_no: int,
    name: str,
    short_name: str | None,
    description: str,
    goal_kind: str,
    deadline: str | None,
    weekly_budget_minutes: int | None,
    completion_criteria: str | None,
    source: str,
    migration_version: str | None,
    created_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO goal_intent_versions (
          id, goal_id, version_no, name, short_name, description, goal_kind,
          deadline, weekly_budget_minutes, completion_criteria, source,
          migration_version, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, goal_id, version_no, name, short_name, description, goal_kind,
            deadline, weekly_budget_minutes, completion_criteria, source,
            migration_version, created_at,
        ),
    )


def get_intent_version(conn: sqlite3.Connection, version_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM goal_intent_versions WHERE id = ?;", (version_id,)
    ).fetchone()


def current_intent_version(conn: sqlite3.Connection, goal_id: str) -> sqlite3.Row | None:
    """Newest intent version of a goal, or ``None`` when it has none yet."""
    return conn.execute(
        """
        SELECT * FROM goal_intent_versions
        WHERE goal_id = ?
        ORDER BY version_no DESC
        LIMIT 1;
        """,
        (goal_id,),
    ).fetchone()


def next_intent_version_no(conn: sqlite3.Connection, goal_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(version_no), 0) + 1 FROM goal_intent_versions WHERE goal_id = ?;",
        (goal_id,),
    ).fetchone()
    return int(row[0])


def list_intent_versions(conn: sqlite3.Connection, goal_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            """
            SELECT * FROM goal_intent_versions
            WHERE goal_id = ?
            ORDER BY version_no DESC;
            """,
            (goal_id,),
        ).fetchall()
    )


# ---------------------------------------------------------------------------
# Lifecycle events
# ---------------------------------------------------------------------------


def insert_lifecycle_event(
    conn: sqlite3.Connection,
    *,
    id: str,
    goal_id: str,
    event_kind: str,
    from_status: str | None,
    to_status: str,
    note: str | None,
    occurred_at: str,
    created_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO goal_lifecycle_events (
          id, goal_id, event_kind, from_status, to_status, note, occurred_at, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (id, goal_id, event_kind, from_status, to_status, note, occurred_at, created_at),
    )


def latest_lifecycle_event(conn: sqlite3.Connection, goal_id: str) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT * FROM goal_lifecycle_events
        WHERE goal_id = ?
        ORDER BY rowid DESC
        LIMIT 1;
        """,
        (goal_id,),
    ).fetchone()


def list_lifecycle_events(conn: sqlite3.Connection, goal_id: str) -> list[sqlite3.Row]:
    """Insertion order: the lifecycle is a story, not a sorted set."""
    return list(
        conn.execute(
            "SELECT * FROM goal_lifecycle_events WHERE goal_id = ? ORDER BY rowid;",
            (goal_id,),
        ).fetchall()
    )


# ---------------------------------------------------------------------------
# Completion confirmations
# ---------------------------------------------------------------------------


def insert_completion_confirmation(
    conn: sqlite3.Connection,
    *,
    id: str,
    goal_id: str,
    confirmation_no: int,
    intent_version_id: str,
    confirmed_at: str,
    created_at: str,
) -> None:
    """Append the assertion "this intent version was current when I finished".

    ``confirmation_no`` is the ordering key; the database rejects a number that is
    not the next one, a second confirmation of the same version, and any update or
    delete afterwards.
    """
    conn.execute(
        """
        INSERT INTO goal_completion_confirmations (
          id, goal_id, confirmation_no, intent_version_id, confirmed_at, created_at
        ) VALUES (?, ?, ?, ?, ?, ?);
        """,
        (id, goal_id, confirmation_no, intent_version_id, confirmed_at, created_at),
    )


def next_confirmation_no(conn: sqlite3.Connection, goal_id: str) -> int:
    row = conn.execute(
        """
        SELECT COALESCE(MAX(confirmation_no), 0) + 1
        FROM goal_completion_confirmations
        WHERE goal_id = ?;
        """,
        (goal_id,),
    ).fetchone()
    return int(row[0])


def find_completion_confirmation(
    conn: sqlite3.Connection, goal_id: str, intent_version_id: str
) -> sqlite3.Row | None:
    """The confirmation of one specific intent version, if the user ever gave one.

    ``latest_completion_confirmation`` answers "which version is current", which
    cannot answer "was *this* version confirmed before": a goal confirmed at v1
    and again at v2 has two rows and only one of them is the newest. A retried
    confirmation request needs that per-version identity lookup, so it is a read
    here instead of a scan in the application layer (which must not hold SQL).
    """
    return conn.execute(
        """
        SELECT * FROM goal_completion_confirmations
        WHERE goal_id = ? AND intent_version_id = ?;
        """,
        (goal_id, intent_version_id),
    ).fetchone()


def latest_completion_confirmation(
    conn: sqlite3.Connection, goal_id: str
) -> sqlite3.Row | None:
    """The newest confirmation of a goal, ordered by number rather than by time.

    ``confirmed_at`` is a record of when the user pressed complete; it is never
    compared to decide which confirmation is current, because the clock only has
    second-level precision and two confirmations can share a timestamp.
    """
    return conn.execute(
        """
        SELECT * FROM goal_completion_confirmations
        WHERE goal_id = ?
        ORDER BY confirmation_no DESC
        LIMIT 1;
        """,
        (goal_id,),
    ).fetchone()


# ---------------------------------------------------------------------------
# Capabilities and phases
# ---------------------------------------------------------------------------


def insert_capability(
    conn: sqlite3.Connection,
    *,
    id: str,
    goal_id: str,
    name: str,
    description: str,
    sort_order: int,
    created_at: str,
    updated_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO goal_capabilities (
          id, goal_id, name, description, sort_order, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?);
        """,
        (id, goal_id, name, description, sort_order, created_at, updated_at),
    )


def get_capability(conn: sqlite3.Connection, capability_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM goal_capabilities WHERE id = ?;", (capability_id,)
    ).fetchone()


def list_capabilities(conn: sqlite3.Connection, goal_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            """
            SELECT * FROM goal_capabilities
            WHERE goal_id = ?
            ORDER BY sort_order, name;
            """,
            (goal_id,),
        ).fetchall()
    )


def insert_phase(
    conn: sqlite3.Connection,
    *,
    id: str,
    goal_id: str,
    name: str,
    description: str,
    status: str,
    sort_order: int,
    start_on: str | None,
    end_on: str | None,
    created_at: str,
    updated_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO goal_phases (
          id, goal_id, name, description, status, sort_order, start_on, end_on,
          created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, goal_id, name, description, status, sort_order, start_on, end_on,
            created_at, updated_at,
        ),
    )


def get_phase(conn: sqlite3.Connection, phase_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM goal_phases WHERE id = ?;", (phase_id,)).fetchone()


def list_phases(conn: sqlite3.Connection, goal_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM goal_phases WHERE goal_id = ? ORDER BY sort_order, name;",
            (goal_id,),
        ).fetchall()
    )


# ---------------------------------------------------------------------------
# Plan revisions (proposals have ``revision_no IS NULL``)
# ---------------------------------------------------------------------------


def insert_plan_revision(
    conn: sqlite3.Connection,
    *,
    id: str,
    goal_id: str,
    revision_no: int | None,
    proposal_revision_id: str | None,
    title: str,
    summary: str,
    created_at: str,
    accepted_at: str | None,
) -> None:
    conn.execute(
        """
        INSERT INTO plan_revisions (
          id, goal_id, revision_no, proposal_revision_id, title, summary,
          created_at, accepted_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, goal_id, revision_no, proposal_revision_id, title, summary,
            created_at, accepted_at,
        ),
    )


def get_plan_revision(conn: sqlite3.Connection, revision_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM plan_revisions WHERE id = ?;", (revision_id,)
    ).fetchone()


def list_plan_revisions(conn: sqlite3.Connection, goal_id: str) -> list[sqlite3.Row]:
    """Accepted revisions by number, newest first; proposals last."""
    return list(
        conn.execute(
            """
            SELECT * FROM plan_revisions
            WHERE goal_id = ?
            ORDER BY revision_no IS NULL, revision_no DESC, rowid DESC;
            """,
            (goal_id,),
        ).fetchall()
    )


def current_plan_revision(conn: sqlite3.Connection, goal_id: str) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT * FROM plan_revisions
        WHERE goal_id = ? AND revision_no IS NOT NULL
        ORDER BY revision_no DESC
        LIMIT 1;
        """,
        (goal_id,),
    ).fetchone()


def next_plan_revision_no(conn: sqlite3.Connection, goal_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(revision_no), 0) + 1 FROM plan_revisions WHERE goal_id = ?;",
        (goal_id,),
    ).fetchone()
    return int(row[0])


def find_adopted_revision(
    conn: sqlite3.Connection, proposal_revision_id: str
) -> sqlite3.Row | None:
    """The accepted revision a proposal became, or ``None`` if not adopted yet."""
    return conn.execute(
        "SELECT * FROM plan_revisions WHERE proposal_revision_id = ?;",
        (proposal_revision_id,),
    ).fetchone()


# ---------------------------------------------------------------------------
# Plan tasks
# ---------------------------------------------------------------------------


def insert_plan_task(
    conn: sqlite3.Connection,
    *,
    id: str,
    plan_revision_id: str,
    goal_id: str,
    phase_id: str | None,
    capability_id: str | None,
    title: str,
    description: str,
    status: str,
    sort_order: int,
    due_on: str | None,
    estimated_minutes: int | None,
    completed_at: str | None,
    created_at: str,
    updated_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO plan_tasks (
          id, plan_revision_id, goal_id, phase_id, capability_id, title,
          description, status, sort_order, due_on, estimated_minutes,
          completed_at, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, plan_revision_id, goal_id, phase_id, capability_id, title,
            description, status, sort_order, due_on, estimated_minutes,
            completed_at, created_at, updated_at,
        ),
    )


def get_plan_task(conn: sqlite3.Connection, task_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM plan_tasks WHERE id = ?;", (task_id,)).fetchone()


def list_plan_tasks(conn: sqlite3.Connection, plan_revision_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            """
            SELECT * FROM plan_tasks
            WHERE plan_revision_id = ?
            ORDER BY sort_order, rowid;
            """,
            (plan_revision_id,),
        ).fetchall()
    )


def update_plan_task_status(
    conn: sqlite3.Connection,
    *,
    task_id: str,
    status: str,
    completed_at: str | None,
    updated_at: str,
    expected_status: str,
) -> int:
    """Move a task out of ``expected_status``; the precondition is in the WHERE.

    A concurrent writer that changed the status first makes this a no-op, which
    the service turns into ``REVISION_CONFLICT`` instead of overwriting it.
    """
    cursor = conn.execute(
        """
        UPDATE plan_tasks
        SET status = ?, completed_at = ?, updated_at = ?
        WHERE id = ? AND status = ?;
        """,
        (status, completed_at, updated_at, task_id, expected_status),
    )
    return cursor.rowcount


def update_plan_task_details(
    conn: sqlite3.Connection,
    *,
    task_id: str,
    title: str,
    description: str,
    due_on: str | None,
    estimated_minutes: int | None,
    updated_at: str,
) -> int:
    """Edit the editable labels of a task; status is owned by its own transition."""
    cursor = conn.execute(
        """
        UPDATE plan_tasks
        SET title = ?, description = ?, due_on = ?, estimated_minutes = ?,
            updated_at = ?
        WHERE id = ?;
        """,
        (title, description, due_on, estimated_minutes, updated_at, task_id),
    )
    return cursor.rowcount


def count_plan_tasks_by_status(
    conn: sqlite3.Connection, plan_revision_id: str
) -> dict[str, int]:
    """Task counts for one revision; a status with no rows is simply absent."""
    rows = conn.execute(
        """
        SELECT status, COUNT(*) AS total
        FROM plan_tasks
        WHERE plan_revision_id = ?
        GROUP BY status;
        """,
        (plan_revision_id,),
    ).fetchall()
    return {str(row["status"]): int(row["total"]) for row in rows}
