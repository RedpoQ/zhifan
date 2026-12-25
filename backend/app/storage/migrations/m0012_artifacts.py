"""0012: teaching artifacts produced by ``artifact.create``.

Contract: `docs/architecture/DESKTOP_V1_CONTRACTS.md` §6.1. The table is the
only place a produced lesson / OpenUI document is stored, so the agent's
``artifact_ready`` event has something to be read back from.

What this step deliberately does *not* do:

* it does not validate the component tree. ``document_json`` holds what the model
  produced, ``raw`` holds the model's original text, and the whitelist decoding
  lives in the frontend ``decodeOpenUIArtifact``. A backend that "verified" the
  tree here would claim an authority it does not have;
* it does not create an update path. ``revision`` starts at 1 and this slice is
  write-once, read-after: no ``update_artifact`` exists, so no trigger is needed
  to protect history that is never rewritten;
* it does not decide what ``ephemeral`` means. The flag is stored as given; the
  cleanup policy from plan §6.4 is out of scope for this slice;
* it touches no file, so the cross-resource ordering in
  `docs/ARCHITECTURE_CONTRACT.md` §6 (staging → rename → commit) does not apply:
  one row is the whole write.

``id`` is a domain-stable ``art_<32 hex>`` identifier. A file path, URL or paneId
would make the artifact unrecoverable after a restart, so those are not ids.
"""
from __future__ import annotations

import sqlite3

from . import Migration

TABLES = ("artifacts",)

STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS artifacts (
      id              TEXT PRIMARY KEY,
      kind            TEXT NOT NULL CHECK (kind IN ('openui','lesson')),
      title           TEXT NOT NULL,
      renderer_kind   TEXT NOT NULL,
      schema_version  INTEGER NOT NULL,
      catalog_version INTEGER NOT NULL,
      raw             TEXT NOT NULL,
      document_json   TEXT NOT NULL,
      sources_json    TEXT NOT NULL DEFAULT '[]',
      ephemeral       INTEGER NOT NULL DEFAULT 0 CHECK (ephemeral IN (0,1)),
      revision        INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
      run_id          TEXT,
      created_at      TEXT NOT NULL,
      updated_at      TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_artifacts_run_id ON artifacts(run_id)
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the artifact table and its run index. Runs inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(version="0012_artifacts", name="artifacts", apply=apply)
