"""Ordered schema migration steps and the contract every step must honour.

The repository keeps `app/storage/schema.sql` plus
`database._migrate_existing_database` as the frozen `0001_baseline` structure
(idempotent structural probing, never replayed from here). Everything added
after that baseline lives in this package, one module per version:

    migrations/__init__.py          this contract + the registry
    migrations/m0002_<name>.py      one step: ``MIGRATION = Migration(...)``

Rules for a step (enforced by ``database._apply_schema_migrations``):

* ``apply(conn)`` runs inside a single ``BEGIN IMMEDIATE`` owned by the runner.
  It must never commit, roll back, or open its own connection.
* Use ``conn.execute(sql)`` per statement. ``conn.executescript`` is forbidden:
  it issues an implicit COMMIT first and would silently split the transaction.
* ``PRAGMA foreign_keys`` stays ON; the runner runs ``PRAGMA foreign_key_check``
  after the step and rolls the whole step back when it finds a violation.
* Steps must be forward-only and self-contained: no reads of live files, no
  network, no imports from ``app.services`` (architecture gate G1) and no
  ``sqlite3.connect`` (G8).
* A step's ``version`` is ``NNNN_snake_name`` with a zero-padded four digit
  prefix; ordering is plain string ordering of that prefix.

Numbers are allocated up front and must not be reused: the runner applies every
registered version that is missing from the ledger, in version order, so a step
registered *after* a higher number has shipped still runs on the next start
(late, not skipped). That is why a Work asks W1 for a number before writing DDL
instead of picking one locally.
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from typing import Callable, Sequence

import sqlite3


BASELINE_VERSION = "0001_baseline"
_VERSION_RE = re.compile(r"^\d{4}_[a-z0-9_]+$")


class MigrationFailed(RuntimeError):
    """A registered step could not be applied; the step was rolled back."""

    def __init__(self, version: str, reason: str, *, cause: BaseException | None = None) -> None:
        self.version = version
        self.reason = reason
        super().__init__(f"schema migration {version} failed: {reason}")
        if cause is not None:
            self.__cause__ = cause


@dataclass(frozen=True, slots=True)
class Migration:
    version: str
    name: str
    apply: Callable[[sqlite3.Connection], None]

    def __post_init__(self) -> None:
        if not _VERSION_RE.match(self.version):
            raise ValueError(f"migration version must look like 0002_snake_name: {self.version!r}")


def _load_registry() -> tuple[Migration, ...]:
    # Imported lazily per module so adding a step is a one-line change and the
    # package stays free of import cycles with app.storage.database.
    from .m0002_activity_observation import MIGRATION as activity_observation
    from .m0003_notes import MIGRATION as notes
    from .m0004_agent_tables import MIGRATION as agent_tables
    from .m0005_goal_planning import MIGRATION as goal_planning
    from .m0006_review_sessions import MIGRATION as review_sessions
    from .m0007_workspace_snapshots import MIGRATION as workspace_snapshots
    from .m0008_note_organization import MIGRATION as note_organization
    from .m0009_review_feedback import MIGRATION as review_feedback
    from .m0010_note_links import MIGRATION as note_links
    from .m0011_backups import MIGRATION as backups
    from .m0012_artifacts import MIGRATION as artifacts

    return (
        activity_observation,
        notes,
        agent_tables,
        goal_planning,
        review_sessions,
        workspace_snapshots,
        note_organization,
        review_feedback,
        note_links,
        backups,
        artifacts,
    )


def registered() -> tuple[Migration, ...]:
    """Every known step in ascending version order."""
    migrations = _load_registry()
    versions = [migration.version for migration in migrations]
    if len(set(versions)) != len(versions):
        raise ValueError("duplicate migration version registered")
    return tuple(sorted(migrations, key=lambda migration: migration.version))


def baseline_and_steps() -> Sequence[str]:
    """Every version the current code expects, for diagnostics and tests."""
    return (BASELINE_VERSION, *(migration.version for migration in registered()))


def created_tables() -> frozenset[str]:
    """Every table the registered steps create.

    A step may expose ``TABLES``; schema tests use this to assert "the upgrade
    added exactly the expected tables" without hardcoding a list that rots as
    soon as another Work registers a step.
    """
    tables: set[str] = set()
    for migration in registered():
        module = sys.modules[migration.apply.__module__]
        tables.update(getattr(module, "TABLES", ()))
    return frozenset(tables)
