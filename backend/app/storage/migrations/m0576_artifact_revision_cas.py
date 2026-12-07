"""0576: an artifact revision advances by one, and a saved revision never changes.

``artifacts`` has carried ``revision`` since 0012 with a single ``CHECK
(revision >= 1)``, and ``artifact_repository.refresh_explainer`` is the only
statement in the tree that writes it: it copies the current envelope to
``<id>@<revision>`` and then advances the live row by one. Nothing at the
storage layer held that shape, so three things were possible that the service
contract (§6.1/§6.2) says are not:

* a saved revision (``<id>@<n>``) could be rewritten or deleted. The rows *are*
  the history a pinned read returns (``get_archived_revision``), so a later
  build could silently change what a learner was shown yesterday;
* the live row's ``revision`` could jump by anything. ``revision`` is the
  compare-and-set token ``update_artifact`` now takes as ``expected_revision``;
  a jump would make one caller's expectation match a revision it never read;
* a copy that re-used an existing ``<id>@<revision>`` key silently kept the old
  bytes (``INSERT OR REPLACE`` semantics) instead of losing the race loudly.

The step adds no column and moves no row: ``revision`` already exists and the
service-side CAS is the code change this issue owns. What was missing is the
refusal. Three triggers state it, and they are re-runnable
(``IF NOT EXISTS``), so the step can be applied to a database that already ran a
build of this same file.

``instr(id, '@')`` identifies a saved revision: the archive key is the only
place an ``@`` appears, and ``artifact_service._readable_identifier`` refuses
``@`` in a public id, so no live artifact can wear a saved revision's id.

The archived-row guards also cover ``DELETE``: there is no delete path in the
tree today, and the guard is what keeps a future cleanup pass from erasing the
history that pinned reads depend on.
"""
from __future__ import annotations

import sqlite3

from . import Migration

VERSION = "0576_artifact_revision_cas"
TABLE = "artifacts"

ARCHIVED_REVISION_UPDATE_GUARD = "artifacts_archived_revision_immutable_update"
ARCHIVED_REVISION_DELETE_GUARD = "artifacts_archived_revision_immutable_delete"
REVISION_ADVANCE_GUARD = "artifacts_revision_advances_by_one"

#: The only character that appears in a saved revision's key, never in a live id.
ARCHIVE_SEPARATOR = "@"

_SAVED_REVISION = f"instr(OLD.id, '{ARCHIVE_SEPARATOR}') > 0"
_LIVE_ARTIFACT = f"instr(OLD.id, '{ARCHIVE_SEPARATOR}') = 0"

STATEMENTS: tuple[str, ...] = (
    f"""
    CREATE TRIGGER IF NOT EXISTS {ARCHIVED_REVISION_UPDATE_GUARD}
    BEFORE UPDATE ON {TABLE}
    WHEN {_SAVED_REVISION}
    BEGIN
      SELECT RAISE(ABORT, 'a saved artifact revision is immutable: write a new revision of the live artifact');
    END
    """,
    f"""
    CREATE TRIGGER IF NOT EXISTS {ARCHIVED_REVISION_DELETE_GUARD}
    BEFORE DELETE ON {TABLE}
    WHEN {_SAVED_REVISION}
    BEGIN
      SELECT RAISE(ABORT, 'a saved artifact revision is immutable: deleting it would erase what the learner read');
    END
    """,
    f"""
    CREATE TRIGGER IF NOT EXISTS {REVISION_ADVANCE_GUARD}
    BEFORE UPDATE OF revision ON {TABLE}
    WHEN {_LIVE_ARTIFACT} AND NEW.revision <> OLD.revision + 1
    BEGIN
      SELECT RAISE(ABORT, 'an artifact revision advances by exactly one; the current revision is the compare-and-set token');
    END
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Install the revision guards inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(version=VERSION, name="artifact_revision_cas", apply=apply)
