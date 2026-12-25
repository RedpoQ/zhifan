"""0574: a study-thread receipt that carries business data cannot be deleted.

``study_thread_receipts`` was introduced as a replay cache. 0020's own comment
says deleting a receipt "only loses the ability to replay". Three owners later
began treating the row itself as their only store:

* ``generate_structured_practice_pack``: the pack version lives in ``$.pack`` and
  is read back by ``find_active_pack_receipt``. There is no second copy of it;
* ``submit_practice_pack_item``: the row *is* the submit lock of one pack item and
  the committed answer of that item;
* a coach acceptance: ``accept_coach_recommendation`` for an explain step, and a
  ``start_challenge`` receipt committed under a ``coach-recommendation:<id>`` key
  for a practice step. The status projection reads that row to decide whether a
  recommendation was accepted, so deleting it re-opens an accepted suggestion.

So a "delete receipts older than N days" pass would erase committed business
data, and nothing stopped it. This step makes SQLite refuse the delete on exactly
those rows (#553 §8 item 3, option A: guard now, move the data in a later
milestone). No row moves, no column changes, no service write path changes.

The predicate names what the code writes today, not what a comment claims: the
three commands above, plus any key carrying a reserved prefix
(``practice-pack:`` / ``coach-recommendation:``), which the services own and a
client may no longer choose. ``BUSINESS_COMMANDS`` and ``RESERVED_PREFIXES`` are
pinned to the owning modules by ``tests/test_study_thread_receipt_guards.py``, so
renaming a command fails a test instead of quietly widening the hole.

Every other receipt keeps 0020's contract and stays deletable: its only reader is
``find_receipt`` (replay), so deleting it costs a retry, not data.

The same step swaps the index. Both receipt lookups always constrain
``thread_id`` *and* ``command`` (``find_active_pack_receipt``,
``list_practice_pack_submission_receipts``); ``thread_id`` alone is not
selective inside one thread's append-only log. Measured with ``EXPLAIN QUERY
PLAN`` on 800 receipts in one thread (three runs, `.logs/t12a/index-eqp.txt`):
before, ``SEARCH ... USING INDEX idx_study_thread_receipts_thread
(thread_id=?)`` and 30–60 µs per pack lookup / 100–130 µs per submission
lookup; after, ``SEARCH ... USING INDEX
idx_study_thread_receipts_thread_command (thread_id=? AND command=?)`` and 4–7
µs / 60–100 µs. An expression index over ``json_extract`` was measured too and
SQLite never chose it, so none is created. The composite covers every
``thread_id`` prefix lookup the single-column index served (including the
inbound foreign key check); keeping both buys nothing, and the 20000-insert
difference between the variants is inside run-to-run noise.

The step is re-runnable: the trigger and the index use ``IF NOT EXISTS`` and the
old index uses ``IF EXISTS``.
"""
from __future__ import annotations

import sqlite3

from . import Migration

VERSION = "0574_study_thread_receipt_guards"
TABLE = "study_thread_receipts"
TRIGGER = "study_thread_receipts_business_data_no_delete"

#: Commands whose receipt is the only record of committed business state.
BUSINESS_COMMANDS = (
    "generate_structured_practice_pack",
    "submit_practice_pack_item",
    "accept_coach_recommendation",
)

#: Key namespaces the services own. A receipt wearing one is internal by
#: construction, whatever its command says.
RESERVED_PREFIXES = ("practice-pack:", "coach-recommendation:")

LEGACY_INDEX = "idx_study_thread_receipts_thread"
THREAD_COMMAND_INDEX = "idx_study_thread_receipts_thread_command"


def _trigger_sql() -> str:
    commands = ",\n         ".join(f"'{command}'" for command in BUSINESS_COMMANDS)
    prefixes = "\n      OR ".join(
        f"OLD.idempotency_key GLOB '{prefix}*'" for prefix in RESERVED_PREFIXES
    )
    return f"""
CREATE TRIGGER IF NOT EXISTS {TRIGGER}
BEFORE DELETE ON {TABLE}
WHEN OLD.command IN (
         {commands}
       )
      OR {prefixes}
BEGIN
  SELECT RAISE(ABORT, 'study thread receipt carries committed business data and cannot be deleted');
END
"""


def apply(connection: sqlite3.Connection) -> None:
    """Guard the business rows inside the runner's transaction."""
    connection.execute(_trigger_sql())
    connection.execute(
        f"CREATE INDEX IF NOT EXISTS {THREAD_COMMAND_INDEX}"
        f" ON {TABLE}(thread_id, command)"
    )
    connection.execute(f"DROP INDEX IF EXISTS {LEGACY_INDEX}")


MIGRATION = Migration(
    version=VERSION, name="study_thread_receipt_guards", apply=apply
)
