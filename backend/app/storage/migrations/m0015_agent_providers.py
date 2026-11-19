"""0015: persisted Agent provider configuration and per-model prices.

Before this step a provider existed only in ``ProviderProfileRegistry`` (an
in-memory object the composition root built from scratch on every start), and
prices were a constructor argument nobody filled. The settings surface has to
survive a restart, so the two facts become rows here.

Two deliberate properties of the shape:

* ``credential_ref`` is a *locator* (a ``secret_store`` target), never a value.
  A local gateway needs no key at all, so the column is nullable — "no
  credential configured" is a legal state, not a broken one.
* ``models_json`` carries the model list and the current model id, because a
  provider's model catalog is configuration, not a measurement. Only ``id`` and
  ``name`` are required per entry; ``maxTokens`` is read when present (it becomes
  the run's ``max_output_tokens``). Nothing in the row holds a token or a cost.

``agent_model_prices`` is keyed by ``(provider_id, model_id)`` — the same pair a
``provider_calls`` row carries — and its unit is *per million tokens*, which is
how providers quote prices. The single conversion into the internal per-1k
``PriceEntry`` lives in ``app/services/agent/provider_service.py``; doing it at
read time in a SQL expression would scatter the unit. A provider's prices are
deleted with the provider: a price without its provider cannot be applied.

No learning table is touched, and nothing is backfilled: an existing database
simply has no providers configured, which is exactly the state the Agent
capability endpoint already reports.
"""
from __future__ import annotations

import sqlite3

from . import Migration

TABLES = (
    "agent_providers",
    "agent_model_prices",
)

# Written out literally (no f-string): a recorded step is immutable, and the
# enum sets are pinned against the runtime constants by
# ``tests/test_agent_provider_config.py`` so the two cannot drift silently.
STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS agent_providers (
      id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
      name TEXT NOT NULL CHECK(length(trim(name)) > 0),
      kind TEXT NOT NULL CHECK(kind IN ('api_key', 'subscription')),
      protocol TEXT NOT NULL CHECK(protocol IN ('openai-compatible', 'dsh-adapter')),
      base_url TEXT NOT NULL CHECK(length(trim(base_url)) > 0),
      credential_ref TEXT,
      models_json TEXT NOT NULL DEFAULT '[]'
        CHECK(json_valid(models_json) AND json_type(models_json) = 'array'),
      current_model_id TEXT,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    )
    """,
    # The usage report scans a time window across every run; the existing index
    # starts at ``run_id`` and cannot serve that range.
    """
    CREATE INDEX IF NOT EXISTS idx_provider_calls_started
    ON provider_calls(started_at)
    """,
    """
    CREATE TABLE IF NOT EXISTS agent_model_prices (
      provider_id TEXT NOT NULL,
      model_id TEXT NOT NULL CHECK(length(trim(model_id)) > 0),
      input_per_mtok REAL NOT NULL CHECK(input_per_mtok >= 0),
      output_per_mtok REAL NOT NULL CHECK(output_per_mtok >= 0),
      currency TEXT NOT NULL CHECK(length(trim(currency)) > 0),
      price_version TEXT NOT NULL CHECK(length(trim(price_version)) > 0),
      updated_at TEXT NOT NULL,
      PRIMARY KEY (provider_id, model_id),
      FOREIGN KEY(provider_id) REFERENCES agent_providers(id)
        ON DELETE CASCADE ON UPDATE RESTRICT
    )
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the two tables. Runs inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(version="0015_agent_providers", name="agent_providers", apply=apply)
