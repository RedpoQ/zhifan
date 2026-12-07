"""0289: a review card names an Objective version, and may name no material.

Behaviour contract: ``fsrs_cards`` accepts a card whose target is an exact sealed
Objective version with no LearningUnit, old unit cards and their immutable review
history survive the rebuild byte for byte, the ``state`` / ``review_count`` CHECK
texts and the ``idx_fsrs_cards_learning_unit`` index are still there, both inbound
foreign keys still resolve, and the rollback deletes only its ledger row so the
cards created after the migration stay readable.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.services import fsrs_card_service
from app.storage import database, migrations
from app.storage.migrations import m0017_fsrs_cards as m0017
from app.storage.migrations import m0289_fsrs_card_objective_identity as m0289

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "rollback_m0289_fsrs_card_objective_identity.py"
)
INDEX = "idx_fsrs_cards_learning_unit"
STATE_CHECK = "state TEXT NOT NULL CHECK(state IN ('new', 'review'))"
REVIEW_COUNT_CHECK = "review_count INTEGER NOT NULL DEFAULT 0 CHECK(review_count >= 0)"
STAMP = "2026-01-01T12:00:00+00:00"


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def normalized(sql: str) -> str:
    return " ".join(sql.split())


def table_ddl(connection: sqlite3.Connection, name: str) -> str:
    return str(
        connection.execute("SELECT sql FROM sqlite_master WHERE name = ?", (name,)).fetchone()[0]
    )


def columns(connection: sqlite3.Connection, table: str) -> dict[str, int]:
    return {str(row["name"]): int(row["notnull"]) for row in connection.execute(
        f"PRAGMA table_info({table})"
    )}


def row_dump_sha256(
    connection: sqlite3.Connection, table: str, *, only: list[str] | None = None
) -> str:
    """Stable digest of the named columns (default: all), in insertion order."""
    columns_list = only or [
        str(row["name"]) for row in connection.execute(f"PRAGMA table_info({table})")
    ]
    digest = hashlib.sha256()
    for row in connection.execute(f"SELECT {','.join(columns_list)} FROM {table} ORDER BY rowid"):
        digest.update(json.dumps(list(row), ensure_ascii=False, default=str).encode("utf-8"))
    return digest.hexdigest()


def seeded_unit_cards(connection: sqlite3.Connection, count: int = 3) -> None:
    connection.execute(
        """INSERT INTO documents (id, title, file_name, file_path, page_count, status,
             created_at, updated_at, current_content_revision_id)
           VALUES ('doc','资料','a.md','/tmp/a.md',1,'ready',?1,?1,'rev-1')""",
        (STAMP,),
    )
    connection.execute(
        """INSERT INTO chunks (id, document_id, page_start, page_end, content, created_at)
           VALUES ('chunk','doc',1,1,'内容',?1)""",
        (STAMP,),
    )
    connection.execute(
        """INSERT INTO learning_units (id, document_id, title, summary, key_points_json,
             difficulties_json, source_refs_json, content_revision_id, status,
             created_at, updated_at)
           VALUES ('unit','doc','单元','摘要','[]','[]','[{"chunkId":"chunk"}]','rev-1',
                   'active',?1,?1)""",
        (STAMP,),
    )
    for index in range(count):
        connection.execute(
            """INSERT INTO fsrs_cards (id, learning_unit_id, model_version, params_hash,
                 rating_map_version, state, due_at, last_review_at, difficulty, stability,
                 stability_fast, review_count, created_at, updated_at)
               VALUES (?, 'unit', 'fsrs-7', 'params', 'again-hard-good-easy-v1', 'review',
                       ?, ?, 5.0, 3.0, 3.0, 1, ?, ?)""",
            (f"release:unit-{index}", STAMP, STAMP, STAMP, STAMP),
        )
        connection.execute(
            """INSERT INTO fsrs_review_history (id, card_id, rating, reviewed_at,
                 previous_stability, previous_difficulty, next_stability, next_difficulty,
                 model_version, params_hash, rating_map_version)
               VALUES (?, ?, 3, ?, NULL, NULL, 3.0, 5.0, 'fsrs-7', 'params',
                       'again-hard-good-easy-v1')""",
            (f"history-{index}", f"release:unit-{index}", STAMP),
        )


def sealed_material_free_version(
    connection: sqlite3.Connection, *, version_id: str = "ov-free", objective_id: str = "obj-free"
) -> None:
    connection.execute("INSERT INTO objectives(id, created_at) VALUES (?, 't')", (objective_id,))
    connection.execute(
        """INSERT INTO objective_versions(id, objective_id, version_no, action_text,
             content_text, condition_json, criterion_json, construct_family,
             grounding_snapshot_json, created_at)
           VALUES (?, ?, 1, '回忆三个必要条件', '三个必要条件', '{}', '{}',
                   'retrieval_access', '{"formatVersion":1,"sources":[]}', 't')""",
        (version_id, objective_id),
    )
    connection.execute(
        "UPDATE objective_versions SET sealed_at = 't' WHERE id = ?", (version_id,)
    )


def build_pre_0289_database(path: Path) -> None:
    """Every step before 0289, so the old shape can be compared.

    0289 is skipped so the pre-rebuild shape survives; the steps *after* it are
    skipped too, because a database that stopped before 0289 never ran them and
    a later step may rely on the relaxed ``fsrs_cards`` shape (#577's 0577 does).
    The callers upgrade this database again through the real runner, which then
    applies 0289 and everything after it in version order.
    """
    connection = database.get_connection(path)
    try:
        connection.executescript(database._get_schema_path().read_text(encoding="utf-8"))
        database._migrate_existing_database(connection)
        connection.commit()
        connection.execute("BEGIN IMMEDIATE")
        for migration in migrations.registered():
            if migration.version >= m0289.VERSION:
                break
            migration.apply(connection)
        connection.commit()
    finally:
        connection.close()


def rollback_module():
    spec = importlib.util.spec_from_file_location("rollback_m0289", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# 1. the migration
# ---------------------------------------------------------------------------


def test_migration_relaxes_the_unit_and_adds_the_objective_identity(db):
    with closing(database.get_connection(db)) as connection:
        shape = columns(connection, "fsrs_cards")
        assert shape["learning_unit_id"] == 0, "learning_unit_id must be nullable"
        assert "objective_version_id" in shape
        ddl = table_ddl(connection, "fsrs_cards")
        # Byte for byte: a lost or edited CHECK silently changes what a row may be.
        assert STATE_CHECK in ddl
        assert REVIEW_COUNT_CHECK in ddl
        for fragments in (
            "(state = 'new' AND difficulty IS NULL AND stability IS NULL",
            "stability_fast IS NULL AND due_at IS NULL AND last_review_at IS NULL",
            "AND review_count = 0)",
            "(state = 'review' AND difficulty BETWEEN 1 AND 10 AND stability > 0",
            "AND stability_fast > 0 AND due_at IS NOT NULL AND last_review_at IS NOT NULL",
            "AND review_count > 0)",
            "CHECK(objective_version_id IS NOT NULL OR learning_unit_id IS NOT NULL)",
            "FOREIGN KEY(learning_unit_id) REFERENCES learning_units(id)",
            "objective_version_id TEXT REFERENCES objective_versions(id)"
            " ON DELETE RESTRICT ON UPDATE RESTRICT",
        ):
            assert fragments in ddl, fragments
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE name = ?", (m0289.REBUILD_TABLE,)
        ).fetchone()[0] == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert m0289.VERSION in {
            row[0] for row in connection.execute("SELECT version FROM schema_migrations")
        }


def test_migration_keeps_the_index_and_both_inbound_foreign_keys(db):
    with closing(database.get_connection(db)) as connection:
        index_sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?", (INDEX,)
        ).fetchone()
        assert index_sql is not None
        assert normalized(index_sql[0]) == normalized(
            "CREATE INDEX idx_fsrs_cards_learning_unit ON fsrs_cards(learning_unit_id, id)"
        )
        for child, parent_key in (
            ("fsrs_review_history", "card_id"),
            ("release_review_attempts", "card_id"),
        ):
            references = {
                (row["table"], row["from"])
                for row in connection.execute(f"PRAGMA foreign_key_list({child})")
            }
            assert ("fsrs_cards", parent_key) in references, child


@pytest.mark.parametrize(
    "statement",
    [
        # Valid state combination for 'new' is what the CHECK still enforces.
        "INSERT INTO fsrs_cards (id, learning_unit_id, model_version, params_hash,"
        " rating_map_version, state, difficulty, review_count, created_at, updated_at)"
        " VALUES ('bad-state','unit','v','h','r','new',5.0,0,'t','t')",
        # A card with no review target is not a card.
        "INSERT INTO fsrs_cards (id, learning_unit_id, objective_version_id, model_version,"
        " params_hash, rating_map_version, state, review_count, created_at, updated_at)"
        " VALUES ('no-target',NULL,NULL,'v','h','r','new',0,'t','t')",
        # An unknown Objective version is refused by the new foreign key.
        "INSERT INTO fsrs_cards (id, learning_unit_id, objective_version_id, model_version,"
        " params_hash, rating_map_version, state, review_count, created_at, updated_at)"
        " VALUES ('ghost-objective',NULL,'ov-missing','v','h','r','new',0,'t','t')",
    ],
    ids=["illegal_new_state", "no_review_target", "unknown_objective_version"],
)
def test_the_rebuilt_table_still_refuses_illegal_rows(db, statement):
    with closing(database.get_connection(db)) as connection, connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(statement)
        connection.rollback()


def test_a_material_free_objective_card_is_accepted(db):
    with closing(database.get_connection(db)) as connection, connection:
        sealed_material_free_version(connection)
        card = fsrs_card_service.create_card_in_connection(
            connection,
            objective_version_id="ov-free",
            card_id="release:objective:ov-free",
            now=__import__("datetime").datetime.fromisoformat(STAMP),
        )
        assert card["learning_unit_id"] is None
        assert card["objective_version_id"] == "ov-free"
        assert fsrs_card_service.review_target(card).kind == "objective"


def test_the_migration_refuses_an_unsealed_objective_version(db):
    with closing(database.get_connection(db)) as connection, connection:
        connection.execute("INSERT INTO objectives(id, created_at) VALUES ('obj-open','t')")
        connection.execute(
            """INSERT INTO objective_versions(id, objective_id, version_no, action_text,
                 content_text, condition_json, criterion_json, construct_family,
                 grounding_snapshot_json, created_at)
               VALUES ('ov-open','obj-open',1,'回忆','内容','{}','{}','retrieval_access','{}','t')"""
        )
        with pytest.raises(fsrs_card_service.FsrsCardError, match="not sealed"):
            fsrs_card_service.create_card_in_connection(
                connection, objective_version_id="ov-open", card_id="card-open"
            )


# ---------------------------------------------------------------------------
# 2. old cards across the migration
# ---------------------------------------------------------------------------


def test_old_unit_cards_and_their_history_survive_the_rebuild(tmp_path):
    pre = tmp_path / "pre0289.sqlite3"
    build_pre_0289_database(pre)
    with closing(database.get_connection(pre)) as connection, connection:
        seeded_unit_cards(connection)
    with closing(database.get_connection(pre)) as connection:
        assert "learning_unit_id TEXT NOT NULL" in table_ddl(connection, "fsrs_cards")
        # Only the columns an old build knows: the added column is not invented data.
        old_columns = [
            str(row["name"]) for row in connection.execute("PRAGMA table_info(fsrs_cards)")
        ]
        cards_before = row_dump_sha256(connection, "fsrs_cards")
        # Later steps add columns of their own (0577 adds
        # fsrs_review_history.attempt_id), so the digest keeps the columns this
        # step's rebuild must preserve and ignores the ones added after it.
        old_history_columns = [
            str(row["name"])
            for row in connection.execute("PRAGMA table_info(fsrs_review_history)")
        ]
        history_before = row_dump_sha256(
            connection, "fsrs_review_history", only=old_history_columns
        )

    database.init_database(pre)

    with closing(database.get_connection(pre)) as connection:
        assert "learning_unit_id TEXT NOT NULL" not in table_ddl(connection, "fsrs_cards")
        assert row_dump_sha256(connection, "fsrs_cards", only=old_columns) == cards_before
        assert row_dump_sha256(
            connection, "fsrs_review_history", only=old_history_columns
        ) == history_before
        assert connection.execute(
            "SELECT COUNT(*) FROM fsrs_cards WHERE objective_version_id IS NOT NULL"
        ).fetchone()[0] == 0, "a migration must not invent an Objective identity"
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_the_step_is_a_no_op_when_it_ran_twice(tmp_path):
    pre = tmp_path / "twice.sqlite3"
    build_pre_0289_database(pre)
    with closing(database.get_connection(pre)) as connection, connection:
        seeded_unit_cards(connection, count=1)
    database.init_database(pre)
    with closing(database.get_connection(pre)) as connection:
        first = row_dump_sha256(connection, "fsrs_cards")
    connection = database.get_connection(pre)
    try:
        connection.execute("BEGIN IMMEDIATE")
        assert m0289.add_objective_identity(connection) is False
        connection.commit()
    finally:
        connection.close()
    with closing(database.get_connection(pre)) as connection:
        assert row_dump_sha256(connection, "fsrs_cards") == first


# ---------------------------------------------------------------------------
# 3. the rollback
# ---------------------------------------------------------------------------


def test_rollback_keeps_cards_created_after_the_migration_readable(db):
    with closing(database.get_connection(db)) as connection, connection:
        seeded_unit_cards(connection, count=1)
        sealed_material_free_version(connection)
        fsrs_card_service.create_card_in_connection(
            connection,
            objective_version_id="ov-free",
            card_id="release:objective:ov-free",
            now=__import__("datetime").datetime.fromisoformat(STAMP),
        )
        before = row_dump_sha256(connection, "fsrs_cards")
        before_columns = [
            str(row["name"]) for row in connection.execute("PRAGMA table_info(fsrs_cards)")
        ]

    result = rollback_module().rollback(db)
    assert result["ledgerRowsRemoved"] == 1
    assert result["cards"] == 2
    assert result["objectiveCards"] == 1
    assert result["unitCards"] == 1
    assert result["learningUnitIdNullable"] is True
    assert result["objectiveColumnPresent"] is True
    assert result["indexRestored"] is True
    assert result["stateCheckPresent"] is True
    assert result["reviewCountCheckPresent"] is True
    assert result["leftoverRebuildTable"] == 0
    assert result["foreignKeyCheck"] == []
    assert result["integrityCheck"] == "ok"

    with closing(database.get_connection(db)) as connection:
        assert m0289.VERSION not in {
            row[0] for row in connection.execute("SELECT version FROM schema_migrations")
        }
        assert row_dump_sha256(connection, "fsrs_cards", only=before_columns) == before
        # The surviving Objective card is still readable by the reading code.
        card = fsrs_card_service.get_card_in_connection(connection, "release:objective:ov-free")
        assert card is not None
        assert fsrs_card_service.review_target(card).key == "objective:ov-free"

    # The build that owns the migration re-applies it, and both cards survive again.
    database.init_database(db)
    with closing(database.get_connection(db)) as connection:
        assert m0289.VERSION in {
            row[0] for row in connection.execute("SELECT version FROM schema_migrations")
        }
        assert row_dump_sha256(connection, "fsrs_cards", only=before_columns) == before


def test_rollback_refuses_to_tighten_or_drop_and_leaves_the_database_alone(db, capsys):
    module = rollback_module()
    with closing(database.get_connection(db)) as connection, connection:
        seeded_unit_cards(connection, count=1)
    with closing(database.get_connection(db)) as connection:
        before = row_dump_sha256(connection, "fsrs_cards")
        ddl_before = table_ddl(connection, "fsrs_cards")
    for flag in (
        "--restore-not-null",
        "--tighten",
        "--drop-objective-column",
        "--delete-objective-cards",
        "--backfill-learning-unit",
    ):
        assert flag in module.REFUSED_REASONS
        assert module.main(["--db", str(db), flag]) == 3
        message = capsys.readouterr().err
        assert flag in message
        assert "never deletes a card" in message
        assert "stays nullable" in message
    with closing(database.get_connection(db)) as connection:
        assert row_dump_sha256(connection, "fsrs_cards") == before
        assert table_ddl(connection, "fsrs_cards") == ddl_before
        assert m0289.VERSION in {
            row[0] for row in connection.execute("SELECT version FROM schema_migrations")
        }


def test_rollback_expectation_text_matches_the_frozen_0017_source():
    """The CHECK / index text the rollback verifies is the frozen step's own text."""
    module = rollback_module()
    assert module.FROZEN_STATE_CHECK == STATE_CHECK
    assert module.FROZEN_REVIEW_COUNT_CHECK == REVIEW_COUNT_CHECK
    assert STATE_CHECK in m0017.STATEMENTS[0]
    assert REVIEW_COUNT_CHECK in m0017.STATEMENTS[0]
    assert m0017.STATEMENTS[1].replace("IF NOT EXISTS ", "", 1) == module.FROZEN_INDEX_SQL.replace(
        "IF NOT EXISTS ", "", 1
    )
