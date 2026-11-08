"""0002: learning activities, their resources/goals, external records, observations.

Semantics (DESKTOP_V1_CONTRACTS §2, plan §5.3):

* an activity is *that something happened*; it carries no capability claim;
* an observation is one recorded fact with an explicit source type, never a
  grade of the learner;
* ``source_type`` has exactly four values and is frozen by the contract;
* corrections are appended: a new row points at the row it supersedes, the old
  row is never updated (triggers below reject UPDATE/DELETE);
* ``dedupe_key`` is unique, so a retried write cannot produce a second fact;
* observations of new sources land here only. Legacy ``answer_attempts`` /
  ``attempt_self_assessments`` / ``recall_submissions`` stay where they are and
  are read through an adapter (``app/storage/activity_repository.py``).

The composite foreign key from ``learning_observations`` to
``activity_resources`` keeps the invariant "an observation is about a resource
that this activity is linked to": the service links the resource in the same
transaction before inserting the observation.
"""
from __future__ import annotations

import sqlite3

from . import Migration

SOURCE_TYPES = ("user_report", "app_observed", "imported_artifact", "model_inference")
RESOURCE_KINDS = ("note", "document", "reading", "lesson", "openui", "practice", "review")

#: Tables this step creates, in dependency order. Exposed so schema tests can
#: assert the exact set of tables an upgrade adds instead of hardcoding it.
TABLES = (
    "learning_activities",
    "activity_resources",
    "activity_goals",
    "external_learning_records",
    "learning_observations",
)

_SOURCE_TYPE_CHECK = "(" + ", ".join(f"'{value}'" for value in SOURCE_TYPES) + ")"
_RESOURCE_KIND_CHECK = "(" + ", ".join(f"'{value}'" for value in RESOURCE_KINDS) + ")"

STATEMENTS: tuple[str, ...] = (
    f"""
    CREATE TABLE IF NOT EXISTS learning_activities (
      id TEXT PRIMARY KEY NOT NULL,
      activity_kind TEXT NOT NULL CHECK(activity_kind IN
        ('reading', 'practice', 'review', 'external', 'teaching')),
      title TEXT CHECK(title IS NULL OR length(trim(title)) > 0),
      status TEXT NOT NULL DEFAULT 'active'
        CHECK(status IN ('planned', 'active', 'completed', 'abandoned')),
      started_at TEXT NOT NULL,
      ended_at TEXT,
      duration_seconds INTEGER CHECK(duration_seconds IS NULL OR
        (typeof(duration_seconds) = 'integer' AND duration_seconds >= 0)),
      timezone TEXT CHECK(timezone IS NULL OR length(trim(timezone)) > 0),
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    )
    """,
    f"""
    CREATE TABLE IF NOT EXISTS activity_resources (
      activity_id TEXT NOT NULL,
      resource_kind TEXT NOT NULL CHECK(resource_kind IN {_RESOURCE_KIND_CHECK}),
      resource_id TEXT NOT NULL CHECK(length(trim(resource_id)) > 0),
      resource_revision TEXT CHECK(resource_revision IS NULL OR length(trim(resource_revision)) > 0),
      created_at TEXT NOT NULL,
      PRIMARY KEY (activity_id, resource_kind, resource_id),
      FOREIGN KEY(activity_id) REFERENCES learning_activities(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_activity_resources_resource
    ON activity_resources(resource_kind, resource_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS activity_goals (
      activity_id TEXT NOT NULL,
      goal_id TEXT NOT NULL,
      created_at TEXT NOT NULL,
      PRIMARY KEY (activity_id, goal_id),
      FOREIGN KEY(activity_id) REFERENCES learning_activities(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(goal_id) REFERENCES goals(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_activity_goals_goal
    ON activity_goals(goal_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS external_learning_records (
      id TEXT PRIMARY KEY NOT NULL,
      activity_id TEXT,
      raw_text TEXT NOT NULL CHECK(length(trim(raw_text)) > 0),
      parsed_json TEXT NOT NULL DEFAULT '{}'
        CHECK(json_valid(parsed_json) AND json_type(parsed_json) = 'object'),
      occurred_on TEXT CHECK(occurred_on IS NULL OR
        (length(occurred_on) = 10 AND occurred_on GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]')),
      timezone TEXT CHECK(timezone IS NULL OR length(trim(timezone)) > 0),
      reported_at TEXT NOT NULL,
      dedupe_key TEXT NOT NULL UNIQUE CHECK(length(trim(dedupe_key)) > 0),
      request_fingerprint TEXT NOT NULL CHECK(length(request_fingerprint) = 64),
      created_at TEXT NOT NULL,
      FOREIGN KEY(activity_id) REFERENCES learning_activities(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    f"""
    CREATE TABLE IF NOT EXISTS learning_observations (
      id TEXT PRIMARY KEY NOT NULL,
      activity_id TEXT NOT NULL,
      resource_kind TEXT NOT NULL CHECK(resource_kind IN {_RESOURCE_KIND_CHECK}),
      resource_id TEXT NOT NULL CHECK(length(trim(resource_id)) > 0),
      source_type TEXT NOT NULL CHECK(source_type IN {_SOURCE_TYPE_CHECK}),
      method TEXT NOT NULL CHECK(length(trim(method)) > 0),
      hint_used INTEGER NOT NULL DEFAULT 0 CHECK(hint_used IN (0, 1)),
      occurred_at TEXT NOT NULL,
      observed_revision TEXT CHECK(observed_revision IS NULL OR length(trim(observed_revision)) > 0),
      body TEXT NOT NULL DEFAULT '',
      details_json TEXT NOT NULL DEFAULT '{{}}'
        CHECK(json_valid(details_json) AND json_type(details_json) = 'object'),
      dedupe_key TEXT NOT NULL UNIQUE CHECK(length(trim(dedupe_key)) > 0),
      request_fingerprint TEXT NOT NULL CHECK(length(request_fingerprint) = 64),
      supersedes_id TEXT,
      created_at TEXT NOT NULL,
      FOREIGN KEY(activity_id, resource_kind, resource_id)
        REFERENCES activity_resources(activity_id, resource_kind, resource_id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(supersedes_id) REFERENCES learning_observations(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      CHECK(supersedes_id IS NULL OR supersedes_id <> id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_learning_observations_activity
    ON learning_observations(activity_id, occurred_at)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_learning_observations_resource
    ON learning_observations(resource_kind, resource_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_learning_observations_supersedes
    ON learning_observations(supersedes_id)
    """,
    # Append-only: a correction is a new row that supersedes the old one.
    """
    CREATE TRIGGER IF NOT EXISTS learning_observations_no_update
    BEFORE UPDATE ON learning_observations
    BEGIN SELECT RAISE(ABORT, 'learning observation is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS learning_observations_no_delete
    BEFORE DELETE ON learning_observations
    BEGIN SELECT RAISE(ABORT, 'learning observation is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS learning_observations_insert_guard
    BEFORE INSERT ON learning_observations
    BEGIN
      SELECT RAISE(ABORT, 'observation id already exists')
        WHERE EXISTS (SELECT 1 FROM learning_observations WHERE id = NEW.id);
      SELECT RAISE(ABORT, 'superseded observation does not exist')
        WHERE NEW.supersedes_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM learning_observations WHERE id = NEW.supersedes_id);
      SELECT RAISE(ABORT, 'observation already superseded')
        WHERE NEW.supersedes_id IS NOT NULL
          AND EXISTS (SELECT 1 FROM learning_observations WHERE supersedes_id = NEW.supersedes_id);
      SELECT RAISE(ABORT, 'observation dedupe key already used')
        WHERE EXISTS (SELECT 1 FROM learning_observations WHERE dedupe_key = NEW.dedupe_key);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS external_learning_records_insert_guard
    BEFORE INSERT ON external_learning_records
    BEGIN
      SELECT RAISE(ABORT, 'external record id already exists')
        WHERE EXISTS (SELECT 1 FROM external_learning_records WHERE id = NEW.id);
      SELECT RAISE(ABORT, 'external record dedupe key already used')
        WHERE EXISTS (SELECT 1 FROM external_learning_records WHERE dedupe_key = NEW.dedupe_key);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS learning_activities_no_delete
    BEFORE DELETE ON learning_activities
    BEGIN SELECT RAISE(ABORT, 'learning activity history is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS activity_resources_no_delete
    BEFORE DELETE ON activity_resources
    BEGIN SELECT RAISE(ABORT, 'activity resource link is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS activity_goals_no_delete
    BEFORE DELETE ON activity_goals
    BEGIN SELECT RAISE(ABORT, 'activity goal link is append-only'); END
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the activity/observation tables. Runs inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(version="0002_activity_observation", name="activity_observation", apply=apply)
