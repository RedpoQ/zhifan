"""0877: keep the cached prompt-token count on each provider call.

The #763 ledger contract needs input, cached and output tokens per call. The
provider already reports how much of the prompt came from its cache, either as
``prompt_tokens_details.cached_tokens`` or DeepSeek's
``prompt_cache_hit_tokens``; this adds the nullable column that stores that
measurement. A provider that did not report it leaves ``NULL``, never zero.
"""

from __future__ import annotations

import sqlite3

from . import Migration

TABLE = "provider_calls"


def apply(conn: sqlite3.Connection) -> None:
    columns = {str(row[1]) for row in conn.execute(f"PRAGMA table_info({TABLE})")}
    if not columns or "cached_tokens" in columns:
        return
    conn.execute(
        f"ALTER TABLE {TABLE} ADD COLUMN cached_tokens INTEGER"
        " CHECK(cached_tokens IS NULL OR"
        " (typeof(cached_tokens) = 'integer' AND cached_tokens >= 0))"
    )


MIGRATION = Migration(
    version="0877_provider_call_cached_tokens",
    name="provider_call_cached_tokens",
    apply=apply,
)
