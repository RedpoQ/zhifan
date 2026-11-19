"""0023: one explicit authentication mode per Agent provider.

Why this exists: the provider list and ``GET /agent/capability`` have to answer
"can a run of this provider authenticate?" before a request is attempted. The
facts available until now were ``credential_ref`` (a key may be stored) and the
``baseUrl``. From those alone a loopback endpoint is safely keyless and a hosted
provider safely needs a key, but a user-defined endpoint cannot be classified:
guessing "keyless" would show a ready panel that fails with HTTP 401, and
guessing "needs a key" would lock out an intranet gateway that really is keyless.

The missing fact is the user's **explicit declaration**, so this step adds one
nullable column:

* ``NULL`` - no declaration was saved (every row that existed before 0023):
  readiness keeps using the existing inference (known provider identity, then a
  loopback endpoint, then fail-closed "custom"). No backfill: pretending an old
  row had been declared would invent a decision the user never made.
* ``'api_key'`` / ``'local_no_key'`` / ``'custom'`` - the user's choice. It is
  validated by the Service layer and the request model; ``ALTER TABLE`` cannot
  add a CHECK, so the column stays permissive at the storage layer (same trade
  ``0022`` made for its columns).

Nothing else changes: no existing row is rewritten, no table is copied, and
``0015`` stays byte-identical.
"""
from __future__ import annotations

import sqlite3

from . import Migration

TABLE = "agent_providers"
COLUMN = "auth_mode"


def _columns(connection: sqlite3.Connection) -> set[str]:
    return {
        str(row[1])
        for row in connection.execute(f"PRAGMA table_info({TABLE})").fetchall()
    }


def apply(connection: sqlite3.Connection) -> None:
    """Add the nullable declaration column; repeatable and row-preserving."""
    if COLUMN not in _columns(connection):
        connection.execute(f"ALTER TABLE {TABLE} ADD COLUMN {COLUMN} TEXT")


MIGRATION = Migration(
    version="0023_agent_provider_auth_mode",
    name="agent_provider_auth_mode",
    apply=apply,
)
