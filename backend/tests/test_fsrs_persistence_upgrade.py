"""FSRS persistence across a continuous upgrade, an app restart and a rating.

This file encodes the acceptance drill of Issue #128 against synthetic data only:

* an installation that stopped at ``0016_agent_settings`` (a build shipped before
  FSRS existed) must reach the current ledger in one start, with every
  pre-existing row intact, foreign keys enforced and the file's integrity
  untouched; a repeated start must be a no-op;
* FSRS cards and their immutable review history must be readable by a *new*
  interpreter — a real process restart, not a second connection in the same
  process — and scheduling must continue from the persisted memory state.

The neighbours own the other slices: ``test_fsrs_card_service`` (service
contract), ``test_migration_ledger`` / ``test_migrations_versioned`` (ledger
checksums, ordering, step atomicity), ``test_artifact_migration`` and
``test_choice_evidence_migration`` (the DDL each step creates, one step at a
time). The gap this file closes is the *multi-step* jump on a database that
already holds rows, plus restart recovery for FSRS state.
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.services import fsrs_card_service
from app.storage import database, migrations

STEPS = ("0017_fsrs_cards", "0018_artifact_practice_question", "0019_choice_evidence")
STOP_AFTER = "0016_agent_settings"

#: Columns the frozen ``0001_baseline`` backfills at startup for legacy rows
#: (``database._migrate_existing_database`` -> ``history.ensure_instrument_snapshot``).
#: Documented startup repair, so it is asserted rather than ignored.
STARTUP_BACKFILL = {
    "questions": ("instrument_snapshot_json",),
    "answer_attempts": ("observation_context_json",),
}

STAMP = "2026-01-01T00:00:00+00:00"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _ledger(path: Path) -> list[tuple[str, str]]:
    with closing(database.get_connection(path)) as conn:
        return [
            (str(row["version"]), str(row["applied_at"]))
            for row in conn.execute("SELECT version, applied_at FROM schema_migrations ORDER BY version")
        ]


def _tables(path: Path) -> set[str]:
    with closing(database.get_connection(path)) as conn:
        return {
            str(row["name"])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }


def _snapshot(path: Path) -> dict[str, dict[str, object]]:
    """Every user table with its columns and rows, in a stable order."""
    result: dict[str, dict[str, object]] = {}
    with closing(database.get_connection(path)) as conn:
        for table in sorted(_tables(path)):
            if table == "schema_migrations" or table.startswith("sqlite_"):
                continue
            if table.endswith(("_fts", "_fts_data", "_fts_idx", "_fts_docsize", "_fts_config")):
                continue
            columns = [str(row["name"]) for row in conn.execute(f"PRAGMA table_info({table})")]
            rows = [
                {column: row[column] for column in columns}
                for row in conn.execute(f"SELECT * FROM {table}")
            ]
            rows.sort(key=lambda item: json.dumps(item, sort_keys=True, default=str))
            result[table] = {"columns": columns, "rows": rows}
    return result


def _seed_legacy_rows(path: Path) -> None:
    """One row per table the FSRS and choice-evidence steps touch, plus parents."""
    statements = [
        "INSERT INTO documents (id, title, file_name, file_path, page_count, status,"
        " created_at, updated_at, current_content_revision_id)"
        f" VALUES ('doc-1','资料','a.md','/tmp/a.md',1,'ready','{STAMP}','{STAMP}','rev-1')",
        "INSERT INTO chunks (id, document_id, page_start, page_end, section, content,"
        f" token_count, created_at) VALUES ('chunk-1','doc-1',1,1,'节','内容',10,'{STAMP}')",
        "INSERT INTO learning_units (id, document_id, title, summary, key_points_json,"
        " difficulties_json, source_refs_json, content_revision_id, status, created_at,"
        " updated_at) VALUES ('unit-1','doc-1','图 3','摘要','[]','[]',"
        f" '[{{\"chunkId\":\"chunk-1\"}}]','rev-1','active','{STAMP}','{STAMP}')",
        "INSERT INTO questions (id, learning_unit_id, type, interaction_mode, stem, answer,"
        " explanation, options_json, correct_answers_json, distractors_json, created_at)"
        " VALUES ('q-1','unit-1','single_choice','choice','题干','A','因为 A',"
        " '[{\"key\":\"A\",\"label\":\"甲\"},{\"key\":\"B\",\"label\":\"乙\"}]','[\"A\"]','[]',"
        f" '{STAMP}')",
        "INSERT INTO answer_attempts (id, question_id, interaction_mode, user_answer,"
        " answer_payload_json, result, missing_points_json, created_at)"
        f" VALUES ('attempt-1','q-1','choice','B','{{}}','wrong','[]','{STAMP}')",
        "INSERT INTO weakness_items (id, document_id, learning_unit_id, question_id,"
        " attempt_id, missing_point, review_status, created_at, updated_at)"
        f" VALUES ('weak-1','doc-1','unit-1','q-1','attempt-1','漏掉方向','pending','{STAMP}','{STAMP}')",
        "INSERT INTO artifacts (id, kind, title, renderer_kind, schema_version,"
        " catalog_version, raw, document_json, run_id, created_at, updated_at)"
        " VALUES ('art-0','openui','旧卡片','openui',1,1,'{}','{}','run-1',"
        f" '{STAMP}','{STAMP}')",
    ]
    with closing(database.get_connection(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        for statement in statements:
            conn.execute(statement)
        conn.commit()


# ---------------------------------------------------------------------------
# 1. continuous upgrade from a pre-FSRS install
# ---------------------------------------------------------------------------


@pytest.mark.real_migrations
def test_continuous_upgrade_from_a_pre_fsrs_install_keeps_rows_and_constraints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    real_registered = migrations.registered
    legacy = tuple(m for m in real_registered() if m.version <= STOP_AFTER)
    assert legacy and STOP_AFTER in {m.version for m in legacy}
    assert not {m.version for m in legacy} & set(STEPS), "the legacy build must predate 0017"

    monkeypatch.setattr(migrations, "registered", lambda: legacy)
    database.init_database(path)
    assert [version for version, _ in _ledger(path)][-1] == STOP_AFTER
    assert not {"fsrs_cards", "fsrs_review_history"} & _tables(path)
    _seed_legacy_rows(path)
    before = _snapshot(path)

    # One start of the current build has to carry every missing step.
    monkeypatch.setattr(migrations, "registered", real_registered)
    database.init_database(path)

    applied = [version for version, _stamp in _ledger(path)]
    for step in STEPS:
        assert applied.count(step) == 1, f"{step} must be applied exactly once"
    positions = [applied.index(step) for step in STEPS]
    assert positions == sorted(positions), applied
    assert all(stamp for _version, stamp in _ledger(path))
    assert {"fsrs_cards", "fsrs_review_history"} <= _tables(path)
    assert set(_snapshot(path)["artifacts"]["columns"]) - set(before["artifacts"]["columns"]) == {
        "practice_question_id",
        "practice_choice_json",
    }
    assert "evidence_type" in _snapshot(path)["weakness_items"]["columns"]

    after = _snapshot(path)
    for table, snapshot in before.items():
        backfilled = STARTUP_BACKFILL.get(table, ())
        legacy_columns = [name for name in snapshot["columns"] if name not in backfilled]
        keep = lambda rows: [  # noqa: E731 - one comparison, two row sources
            {column: row[column] for column in legacy_columns} for row in rows
        ]
        assert keep(after[table]["rows"]) == keep(snapshot["rows"]), (
            f"pre-existing rows changed in {table}"
        )
        for column in backfilled:
            assert all(row[column] is None for row in snapshot["rows"])
            assert all(row[column] is not None for row in after[table]["rows"])

    # 0018/0019 are additive: no class and no binding is invented for old rows.
    assert [row["evidence_type"] for row in after["weakness_items"]["rows"]] == [None]
    assert [
        (row["practice_question_id"], row["practice_choice_json"])
        for row in after["artifacts"]["rows"]
    ] == [(None, None)], "an old artifact must not gain a practice binding"

    with closing(database.get_connection(path)) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO fsrs_cards (id, learning_unit_id, model_version, params_hash,"
                " rating_map_version, state, review_count, created_at, updated_at)"
                " VALUES ('c-bad','unit-missing','v','h','r','new',0,'t','t')"
            )
        conn.rollback()

    # A repeated start is a no-op: same stamps, same rows, same backfill value.
    stable_ledger, stable_rows = _ledger(path), _snapshot(path)
    database.init_database(path)
    database.init_database(path)
    assert _ledger(path) == stable_ledger
    assert _snapshot(path) == stable_rows


# ---------------------------------------------------------------------------
# 2. FSRS state survives a real process restart
# ---------------------------------------------------------------------------

RESTART_SCRIPT = """
import json, sys
from datetime import datetime
from app.services import fsrs_card_service as service

path = sys.argv[1]
card = service.get_card("card-1", db_path=path)
reviews = service.list_reviews("card-1", db_path=path)
assert card is not None, "the card disappeared across the restart"
for row in reviews:
    assert datetime.fromisoformat(row["reviewed_at"]).tzinfo is not None
# Continue scheduling from the persisted state: a third rating after the restart.
continued = service.record_rating(
    "card-1", 4, db_path=path, now=datetime.fromisoformat(sys.argv[2])
)
print(json.dumps(
    {"card": card, "reviews": reviews, "continued": continued,
     "reviews_after": service.list_reviews("card-1", db_path=path)},
    default=str, ensure_ascii=False,
))
"""


def test_fsrs_cards_and_review_history_survive_a_process_restart(tmp_path: Path) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    _seed_legacy_rows(path)

    fsrs_card_service.create_card("unit-1", db_path=path, card_id="card-1")
    first = datetime(2026, 11, 15, 10, 30, tzinfo=UTC)
    fsrs_card_service.record_rating("card-1", 3, db_path=path, now=first)
    # A +08:00 caller: the stored instant must still be the same UTC moment.
    second = datetime(2026, 11, 17, 20, 0, tzinfo=timezone(timedelta(hours=8)))
    rated = fsrs_card_service.record_rating("card-1", 2, db_path=path, now=second)
    assert rated["review_count"] == 2
    before_restart = fsrs_card_service.get_card("card-1", db_path=path)

    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(fsrs_card_service.__file__).parents[2]) + os.pathsep + env.get("PYTHONPATH", "")
    completed = subprocess.run(
        [sys.executable, "-c", RESTART_SCRIPT, str(path), "2026-11-20T00:00:00+00:00"],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    restored = json.loads(completed.stdout)

    assert restored["card"] == before_restart
    assert restored["card"]["review_count"] == 2
    assert [row["rating"] for row in restored["reviews"]] == [3, 2]
    assert [row["reviewed_at"] for row in restored["reviews"]] == [
        first.isoformat(),
        second.astimezone(UTC).isoformat(),
    ]

    # Scheduling continued from the state the previous process persisted, without
    # rewriting the two rows it already wrote.
    reviews_after = restored["reviews_after"]
    assert [row["rating"] for row in reviews_after] == [3, 2, 4]
    assert reviews_after[2]["previous_stability"] == pytest.approx(reviews_after[1]["next_stability"])
    assert reviews_after[2]["previous_difficulty"] == pytest.approx(reviews_after[1]["next_difficulty"])
    assert restored["continued"]["review_count"] == 3
    assert datetime.fromisoformat(restored["continued"]["due_at"]).tzinfo is not None

    with closing(database.get_connection(path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM fsrs_review_history").fetchone()[0] == 3
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
