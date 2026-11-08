"""0005: product goals (intent versions, lifecycle), capabilities, phases and plans.

Semantics (plan §5.1, §5.2; DESKTOP_V1_CONTRACTS §3):

* ``goals`` keeps its stable identity. Its row stays exactly ``(id, created_at)``;
  everything the user edits lives in append-only ``goal_intent_versions``.
* An intent version is immutable. Editing ``deadline``, completion criteria or any
  other semantic field appends the next version; the "current" intent is the row
  with the highest ``version_no``, so there is no second, mutable pointer column
  that could disagree with the history.
* Lifecycle is an append-only event stream (``created`` / ``resumed`` / ``paused``
  / ``completed`` / ``archived``). Archiving never deletes activities or notes:
  the goal tables are referenced with ``ON DELETE RESTRICT`` and nothing cascades.
* A goal needs no document, no Objective and no task. Nothing below references
  ``goal_versions``, ``objective_versions`` or ``documents``, so the strict
  Slice-1A model (``app/services/goal_objective_service.py``) keeps its own
  semantics and is not touched from here.
* A plan proposal is a ``plan_revisions`` row with ``revision_no IS NULL``. It is
  immutable. Accepting it inserts a *new* revision with ``revision_no = max + 1``
  and copies the proposal's tasks as fresh ``todo`` rows, so every earlier plan
  and its task history stay readable.
* Plan tasks are executable state, not evidence: ``done`` only means the user
  finished the task. It never changes the goal's lifecycle or any capability.
* Unknown time stays ``NULL``; ``0`` is not a synonym for "nothing happened".

Composite foreign keys (``(phase_id, goal_id)``, ``(capability_id, goal_id)``,
``(plan_revision_id, goal_id)``) make "this task's phase belongs to another
goal" impossible instead of merely unlikely.
"""
from __future__ import annotations

import sqlite3

from . import Migration

GOAL_KINDS = ("exam", "project", "open_learning")
LIFECYCLE_STATUSES = ("active", "paused", "completed", "archived")
LIFECYCLE_EVENT_KINDS = ("created", "resumed", "paused", "completed", "archived")
PHASE_STATUSES = ("planned", "active", "completed", "skipped")
TASK_STATUSES = ("todo", "in_progress", "done", "skipped", "cancelled")

#: Tables this step creates, in dependency order. Schema tests assert this exact
#: set instead of hardcoding table names.
TABLES = (
    "goal_intent_versions",
    "goal_lifecycle_events",
    "goal_capabilities",
    "goal_phases",
    "plan_revisions",
    "plan_tasks",
)

def _date_check(column: str) -> str:
    """A local calendar date, never a UTC timestamp shifted by a day."""
    return (
        f"{column} IS NULL OR (length({column}) = 10 AND "
        f"{column} GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]')"
    )


def _in_list(values: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"'{value}'" for value in values) + ")"


STATEMENTS: tuple[str, ...] = (
    # ------------------------------------------------------------------
    # Intent versions (append-only)
    # ------------------------------------------------------------------
    f"""
    CREATE TABLE IF NOT EXISTS goal_intent_versions (
      id TEXT PRIMARY KEY NOT NULL,
      goal_id TEXT NOT NULL,
      version_no INTEGER NOT NULL
        CHECK(typeof(version_no) = 'integer' AND version_no > 0),
      name TEXT NOT NULL CHECK(length(trim(name)) > 0),
      short_name TEXT CHECK(short_name IS NULL OR length(trim(short_name)) > 0),
      description TEXT NOT NULL DEFAULT '',
      goal_kind TEXT NOT NULL CHECK(goal_kind IN {_in_list(GOAL_KINDS)}),
      deadline TEXT CHECK({_date_check("deadline")}),
      weekly_budget_minutes INTEGER
        CHECK(weekly_budget_minutes IS NULL OR
          (typeof(weekly_budget_minutes) = 'integer' AND weekly_budget_minutes > 0)),
      completion_criteria TEXT
        CHECK(completion_criteria IS NULL OR length(trim(completion_criteria)) > 0),
      source TEXT NOT NULL DEFAULT 'user' CHECK(source IN ('user', 'migration')),
      migration_version TEXT,
      created_at TEXT NOT NULL,
      UNIQUE(goal_id, version_no),
      UNIQUE(id, goal_id),
      FOREIGN KEY(goal_id) REFERENCES goals(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_goal_intent_versions_goal
    ON goal_intent_versions(goal_id, version_no)
    """,
    # ------------------------------------------------------------------
    # Lifecycle events (append-only; current status is the newest event)
    # ------------------------------------------------------------------
    f"""
    CREATE TABLE IF NOT EXISTS goal_lifecycle_events (
      id TEXT PRIMARY KEY NOT NULL,
      goal_id TEXT NOT NULL,
      event_kind TEXT NOT NULL CHECK(event_kind IN {_in_list(LIFECYCLE_EVENT_KINDS)}),
      from_status TEXT CHECK(from_status IS NULL OR
        from_status IN {_in_list(LIFECYCLE_STATUSES)}),
      to_status TEXT NOT NULL CHECK(to_status IN {_in_list(LIFECYCLE_STATUSES)}),
      note TEXT CHECK(note IS NULL OR length(trim(note)) > 0),
      occurred_at TEXT NOT NULL,
      created_at TEXT NOT NULL,
      CHECK((event_kind = 'created') = (from_status IS NULL)),
      CHECK(event_kind NOT IN ('created', 'resumed') OR to_status = 'active'),
      CHECK(event_kind <> 'paused' OR to_status = 'paused'),
      CHECK(event_kind <> 'completed' OR to_status = 'completed'),
      CHECK(event_kind <> 'archived' OR to_status = 'archived'),
      CHECK(event_kind <> 'resumed' OR from_status = 'paused'),
      FOREIGN KEY(goal_id) REFERENCES goals(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_goal_lifecycle_events_goal
    ON goal_lifecycle_events(goal_id)
    """,
    # ------------------------------------------------------------------
    # Capability dimensions and phases (user words, not Objective claims)
    # ------------------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS goal_capabilities (
      id TEXT PRIMARY KEY NOT NULL,
      goal_id TEXT NOT NULL,
      name TEXT NOT NULL CHECK(length(trim(name)) > 0),
      description TEXT NOT NULL DEFAULT '',
      sort_order INTEGER NOT NULL DEFAULT 0 CHECK(typeof(sort_order) = 'integer'),
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      UNIQUE(goal_id, name),
      UNIQUE(id, goal_id),
      FOREIGN KEY(goal_id) REFERENCES goals(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    f"""
    CREATE TABLE IF NOT EXISTS goal_phases (
      id TEXT PRIMARY KEY NOT NULL,
      goal_id TEXT NOT NULL,
      name TEXT NOT NULL CHECK(length(trim(name)) > 0),
      description TEXT NOT NULL DEFAULT '',
      status TEXT NOT NULL DEFAULT 'planned'
        CHECK(status IN {_in_list(PHASE_STATUSES)}),
      sort_order INTEGER NOT NULL DEFAULT 0 CHECK(typeof(sort_order) = 'integer'),
      start_on TEXT CHECK({_date_check("start_on")}),
      end_on TEXT CHECK({_date_check("end_on")}),
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      UNIQUE(goal_id, name),
      UNIQUE(id, goal_id),
      CHECK(start_on IS NULL OR end_on IS NULL OR start_on <= end_on),
      FOREIGN KEY(goal_id) REFERENCES goals(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    # ------------------------------------------------------------------
    # Plan proposals and accepted revisions (both immutable)
    # ------------------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS plan_revisions (
      id TEXT PRIMARY KEY NOT NULL,
      goal_id TEXT NOT NULL,
      revision_no INTEGER
        CHECK(revision_no IS NULL OR
          (typeof(revision_no) = 'integer' AND revision_no > 0)),
      proposal_revision_id TEXT,
      title TEXT NOT NULL CHECK(length(trim(title)) > 0),
      summary TEXT NOT NULL DEFAULT '',
      created_at TEXT NOT NULL,
      accepted_at TEXT,
      CHECK((revision_no IS NULL) = (accepted_at IS NULL)),
      CHECK(proposal_revision_id IS NULL OR proposal_revision_id <> id),
      UNIQUE(goal_id, revision_no),
      UNIQUE(id, goal_id),
      FOREIGN KEY(goal_id) REFERENCES goals(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(proposal_revision_id) REFERENCES plan_revisions(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_plan_revisions_goal
    ON plan_revisions(goal_id, revision_no)
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_plan_revisions_adoption
    ON plan_revisions(proposal_revision_id)
    WHERE proposal_revision_id IS NOT NULL
    """,
    # ------------------------------------------------------------------
    # Executable plan tasks
    # ------------------------------------------------------------------
    f"""
    CREATE TABLE IF NOT EXISTS plan_tasks (
      id TEXT PRIMARY KEY NOT NULL,
      plan_revision_id TEXT NOT NULL,
      goal_id TEXT NOT NULL,
      phase_id TEXT,
      capability_id TEXT,
      title TEXT NOT NULL CHECK(length(trim(title)) > 0),
      description TEXT NOT NULL DEFAULT '',
      status TEXT NOT NULL DEFAULT 'todo'
        CHECK(status IN {_in_list(TASK_STATUSES)}),
      sort_order INTEGER NOT NULL DEFAULT 0 CHECK(typeof(sort_order) = 'integer'),
      due_on TEXT CHECK({_date_check("due_on")}),
      estimated_minutes INTEGER
        CHECK(estimated_minutes IS NULL OR
          (typeof(estimated_minutes) = 'integer' AND estimated_minutes > 0)),
      completed_at TEXT,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      CHECK((status = 'done') = (completed_at IS NOT NULL)),
      FOREIGN KEY(plan_revision_id, goal_id)
        REFERENCES plan_revisions(id, goal_id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(phase_id, goal_id) REFERENCES goal_phases(id, goal_id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(capability_id, goal_id) REFERENCES goal_capabilities(id, goal_id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_plan_tasks_revision
    ON plan_tasks(plan_revision_id, sort_order)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_plan_tasks_goal
    ON plan_tasks(goal_id, status)
    """,
    # ------------------------------------------------------------------
    # Immutability and "next version" guards
    # ------------------------------------------------------------------
    """
    CREATE TRIGGER IF NOT EXISTS goal_intent_versions_no_update
    BEFORE UPDATE ON goal_intent_versions
    BEGIN SELECT RAISE(ABORT, 'goal intent version is immutable'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS goal_intent_versions_no_delete
    BEFORE DELETE ON goal_intent_versions
    BEGIN SELECT RAISE(ABORT, 'goal intent version is immutable'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS goal_intent_versions_insert_guard
    BEFORE INSERT ON goal_intent_versions
    BEGIN
      SELECT RAISE(ABORT, 'goal intent version already exists')
        WHERE EXISTS (SELECT 1 FROM goal_intent_versions WHERE id = NEW.id);
      SELECT RAISE(ABORT, 'goal intent version must be the next one')
        WHERE NEW.version_no <> (
          SELECT COALESCE(MAX(version_no), 0) + 1
          FROM goal_intent_versions WHERE goal_id = NEW.goal_id
        );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS goal_lifecycle_events_no_update
    BEFORE UPDATE ON goal_lifecycle_events
    BEGIN SELECT RAISE(ABORT, 'goal lifecycle event is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS goal_lifecycle_events_no_delete
    BEFORE DELETE ON goal_lifecycle_events
    BEGIN SELECT RAISE(ABORT, 'goal lifecycle event is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS goal_lifecycle_events_insert_guard
    BEFORE INSERT ON goal_lifecycle_events
    BEGIN
      SELECT RAISE(ABORT, 'goal lifecycle event already exists')
        WHERE EXISTS (SELECT 1 FROM goal_lifecycle_events WHERE id = NEW.id);
      SELECT RAISE(ABORT, 'first lifecycle event must be created')
        WHERE NEW.event_kind <> 'created'
          AND NOT EXISTS (
            SELECT 1 FROM goal_lifecycle_events WHERE goal_id = NEW.goal_id
          );
      SELECT RAISE(ABORT, 'lifecycle event must continue from the current status')
        WHERE NEW.from_status IS NOT (
          SELECT to_status FROM goal_lifecycle_events
          WHERE goal_id = NEW.goal_id ORDER BY rowid DESC LIMIT 1
        );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS goal_capabilities_no_delete
    BEFORE DELETE ON goal_capabilities
    BEGIN SELECT RAISE(ABORT, 'goal capability history is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS goal_phases_no_delete
    BEFORE DELETE ON goal_phases
    BEGIN SELECT RAISE(ABORT, 'goal phase history is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS plan_revisions_no_update
    BEFORE UPDATE ON plan_revisions
    BEGIN SELECT RAISE(ABORT, 'plan revision is immutable'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS plan_revisions_no_delete
    BEFORE DELETE ON plan_revisions
    BEGIN SELECT RAISE(ABORT, 'plan revision history is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS plan_revisions_insert_guard
    BEFORE INSERT ON plan_revisions
    BEGIN
      SELECT RAISE(ABORT, 'plan revision already exists')
        WHERE EXISTS (SELECT 1 FROM plan_revisions WHERE id = NEW.id);
      SELECT RAISE(ABORT, 'plan revision must be the next one')
        WHERE NEW.revision_no IS NOT NULL
          AND NEW.revision_no <> (
            SELECT COALESCE(MAX(revision_no), 0) + 1
            FROM plan_revisions WHERE goal_id = NEW.goal_id
          );
      SELECT RAISE(ABORT, 'adopted proposal is not a proposal of this goal')
        WHERE NEW.proposal_revision_id IS NOT NULL
          AND NOT EXISTS (
            SELECT 1 FROM plan_revisions
            WHERE id = NEW.proposal_revision_id
              AND goal_id = NEW.goal_id
              AND revision_no IS NULL
          );
      SELECT RAISE(ABORT, 'proposal already adopted')
        WHERE NEW.proposal_revision_id IS NOT NULL
          AND EXISTS (
            SELECT 1 FROM plan_revisions
            WHERE proposal_revision_id = NEW.proposal_revision_id
          );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS plan_tasks_no_delete
    BEFORE DELETE ON plan_tasks
    BEGIN SELECT RAISE(ABORT, 'plan task history is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS plan_tasks_terminal_status
    BEFORE UPDATE ON plan_tasks
    WHEN OLD.status IN ('done', 'cancelled')
    BEGIN
      SELECT RAISE(ABORT, 'plan task is already in a terminal state')
        WHERE NEW.status IS NOT OLD.status;
    END
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the goal/plan tables. Runs inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(version="0005_goal_planning", name="goal_planning", apply=apply)
