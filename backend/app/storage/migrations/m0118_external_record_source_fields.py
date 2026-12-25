"""0118: where a learner-reported external record came from.

Two nullable columns on ``external_learning_records``, one slice:

``platform``
    Short free text ("B站", "Coursera", "Cambridge 19 Test 2"). It is the
    learner's own label, not a closed vocabulary: the parser deliberately does
    not invent a catalogue of providers, and a closed list would reject every
    platform it did not predict. Bounded to 80 characters so one field cannot
    turn into a copy of the record itself.

``source_url``
    The original page the learner read, when they have one. Coarse scheme check
    only: ``http://`` or ``https://``, at most 2048 characters. It is *not*
    validated as a URL (no ``pattern``/``format`` machinery): #479 settled that
    a declared-but-unenforced schema keyword is worse than no keyword, and #118
    only needs a link a reader can open. Anything stricter (host shape, stored
    redirects) would claim a validation this step does not perform.

Neither column is backfilled and neither is NOT NULL:

* ``NULL`` means "written before this column existed" or "the learner did not
  say". Both readers and the API project it as ``null``; there is no third
  value to interpret.
* A blank string is not a value: the Service layer normalises "" to ``NULL``, and
  the ``CHECK`` refuses a stored blank so no writer can bypass that.

Both constraints are added with ``ALTER TABLE ... ADD COLUMN``, which keeps the
existing rows and every ``REFERENCES external_learning_records(id)`` clause
untouched (``note_external_sources``, 0024). Existing rows get ``NULL``, which
satisfies each ``CHECK``. There is no table rebuild.
"""
from __future__ import annotations

import sqlite3

from . import Migration

TABLE = "external_learning_records"

#: Long enough for a product name, short enough that it stays a label.
PLATFORM_MAX_LENGTH = 80
#: Browser-interoperable practical ceiling; not a statement about URL grammar.
SOURCE_URL_MAX_LENGTH = 2048


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {
        str(row[1])
        for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
    }


def apply(connection: sqlite3.Connection) -> None:
    """Add the two provenance columns; repeatable and row-preserving."""
    columns = _columns(connection, TABLE)
    if "platform" not in columns:
        connection.execute(
            f"""
            ALTER TABLE {TABLE} ADD COLUMN platform TEXT
              CHECK(platform IS NULL OR
                    (length(platform) <= {PLATFORM_MAX_LENGTH} AND length(trim(platform)) > 0))
            """
        )
    if "source_url" not in columns:
        connection.execute(
            f"""
            ALTER TABLE {TABLE} ADD COLUMN source_url TEXT
              CHECK(source_url IS NULL OR
                    (length(source_url) <= {SOURCE_URL_MAX_LENGTH}
                     AND (lower(source_url) GLOB 'http://*'
                          OR lower(source_url) GLOB 'https://*')))
            """
        )


MIGRATION = Migration(
    version="0118_external_record_source_fields",
    name="external_record_source_fields",
    apply=apply,
)
