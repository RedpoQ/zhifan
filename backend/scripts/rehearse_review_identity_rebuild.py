"""P1 rehearsal: does the table-rebuild technique work per table, on this SQLite?

Issue #289 needs one rebuild technique proven three times, independently, before
any DDL is written: ``fsrs_cards`` (what P2 actually migrates), ``weakness_items``
and ``review_tasks`` (P5-gated; rehearsed read-only, never migrated here). Each
table has its own constraints and inbound foreign keys, so one green number must
never stand in for the batch.

The rehearsal reproduces the runner's transaction shape exactly:
``BEGIN IMMEDIATE``, per-statement ``conn.execute``, no ``executescript``, no
``COMMIT`` inside the step, ``PRAGMA foreign_keys`` left ON. Inside a transaction
the only constraint switch that works is ``PRAGMA defer_foreign_keys=ON``; the
step turns it back off before returning so the checks still happen inside the
transaction, and the runner's own ``PRAGMA foreign_key_check`` follows the commit.

The rebuild below uses each table's *current* DDL, byte for byte. It proves the
technique, not the migration: P2 is where ``fsrs_cards`` changes shape.

The script never touches the real ``data/`` directory. It either derives a
synthetic database from the registered schema, or copies ``--source`` into a
temporary directory with SQLite's backup API first.

Usage::

    python backend/scripts/rehearse_review_identity_rebuild.py --out .logs/289
    python backend/scripts/rehearse_review_identity_rebuild.py --source <db> --out .logs/289

Exit codes: ``0`` every table passed, ``1`` at least one table failed,
``2`` blocked (no usable source database).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
import uuid
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.storage import database, migrations

REBUILD_SUFFIX = "__rehearsal_rebuild"
TABLES = ("fsrs_cards", "weakness_items", "review_tasks")
STAMP = datetime(2026, 1, 1, 12, tzinfo=UTC).isoformat()


# ---------------------------------------------------------------------------
# synthetic data
# ---------------------------------------------------------------------------


def _seed_source(connection: sqlite3.Connection, *, unit_count: int, cards_per_unit: int) -> None:
    """Material, units, questions, attempts plus the three rehearsed tables.

    Only the three rehearsed tables carry probe rows; the rest exists so their
    foreign keys have real parents and the inbound-key check has something to
    check. Nothing here is derived from a user database.
    """
    connection.execute("BEGIN IMMEDIATE")
    connection.execute(
        """INSERT INTO documents (id, title, file_name, file_path, page_count, status,
             created_at, updated_at, current_content_revision_id)
           VALUES ('doc-1','资料','a.md','/tmp/a.md',1,'ready',?1,?1,'rev-1')""",
        (STAMP,),
    )
    connection.execute(
        """INSERT INTO chunks (id, document_id, page_start, page_end, section, content,
             token_count, created_at)
           VALUES ('chunk-1','doc-1',1,1,'节','内容',10,?1)""",
        (STAMP,),
    )
    for unit_index in range(unit_count):
        unit_id = f"unit-{unit_index}"
        connection.execute(
            """INSERT INTO learning_units (id, document_id, title, summary, key_points_json,
                 difficulties_json, source_refs_json, content_revision_id, status,
                 created_at, updated_at)
               VALUES (?, 'doc-1', ?, '摘要', '[]', '[]',
                       '[{"chunkId":"chunk-1"}]', 'rev-1', 'active', ?, ?)""",
            (unit_id, f"单元 {unit_index}", STAMP, STAMP),
        )
        connection.execute(
            """INSERT INTO questions (id, learning_unit_id, type, interaction_mode, stem,
                 answer, explanation, options_json, correct_answers_json,
                 distractors_json, created_at)
               VALUES (?, ?, 'single_choice', 'choice', '题干', 'A', '因为 A',
                       '[{"key":"A","label":"甲"},{"key":"B","label":"乙"}]', '["A"]', '[]', ?)""",
            (f"q-{unit_index}", unit_id, STAMP),
        )
        connection.execute(
            """INSERT INTO answer_attempts (id, question_id, interaction_mode, user_answer,
                 answer_payload_json, result, missing_points_json, created_at)
               VALUES (?, ?, 'choice', 'B', '{}', 'wrong', '[]', ?)""",
            (f"attempt-{unit_index}", f"q-{unit_index}", STAMP),
        )
        connection.execute(
            """INSERT INTO weakness_items (id, document_id, learning_unit_id, question_id,
                 attempt_id, concept, missing_point, review_status, review_count,
                 created_at, updated_at)
               VALUES (?, 'doc-1', ?, ?, ?, '概念', '漏掉方向', 'pending', 0, ?, ?)""",
            (
                f"weak-{unit_index}", unit_id, f"q-{unit_index}",
                f"attempt-{unit_index}", STAMP, STAMP,
            ),
        )
        connection.execute(
            """INSERT INTO review_tasks (id, weakness_item_id, document_id, learning_unit_id,
                 question_id, source_attempt_id, action_type, status, created_at)
               VALUES (?, ?, 'doc-1', ?, ?, ?, 'review_learning_unit', 'pending', ?)""",
            (
                f"task-{unit_index}", f"weak-{unit_index}", unit_id,
                f"q-{unit_index}", f"attempt-{unit_index}", STAMP,
            ),
        )
        # Child rows for review_tasks, so its inbound keys are exercised too.
        connection.execute(
            """INSERT INTO recall_submissions (question_id, idempotency_key,
                 request_fingerprint, attempt_id, review_task_id)
               VALUES (?, 'recall-key', 'fingerprint', ?, ?)""",
            (f"q-{unit_index}", f"attempt-{unit_index}", f"task-{unit_index}"),
        )
        connection.execute(
            """INSERT INTO review_validation_attempts (answer_attempt_id, review_task_id,
                 idempotency_key, request_fingerprint, result, created_at)
               VALUES (?, ?, 'validation-key', 'fingerprint', 'correct', ?)""",
            (f"attempt-{unit_index}", f"task-{unit_index}", STAMP),
        )
        for card_index in range(cards_per_unit):
            connection.execute(
                """INSERT INTO fsrs_cards (id, learning_unit_id, model_version, params_hash,
                     rating_map_version, state, due_at, last_review_at, difficulty, stability,
                     stability_fast, review_count, created_at, updated_at)
                   VALUES (?, ?, 'fsrs-7', 'params', 'again-hard-good-easy-v1', 'review', ?,
                           ?, 5.0, 3.0, 3.0, 1, ?, ?)""",
                (
                    f"card-{unit_index}-{card_index}", unit_id,
                    STAMP, STAMP, STAMP, STAMP,
                ),
            )
            connection.execute(
                """INSERT INTO fsrs_review_history (id, card_id, rating, reviewed_at,
                     previous_stability, previous_difficulty, next_stability,
                     next_difficulty, model_version, params_hash, rating_map_version)
                   VALUES (?, ?, 3, ?, NULL, NULL, 3.0, 5.0, 'fsrs-7', 'params',
                           'again-hard-good-easy-v1')""",
                (f"history-{unit_index}-{card_index}", f"card-{unit_index}-{card_index}", STAMP),
            )
    connection.commit()


def build_synthetic_database(path: Path, *, unit_count: int, cards_per_unit: int) -> None:
    database.init_database(path)
    with closing(database.get_connection(path)) as connection:
        _seed_source(connection, unit_count=unit_count, cards_per_unit=cards_per_unit)


def copy_database(source: Path, target: Path) -> None:
    """SQLite backup API: a consistent copy of a database someone else is using."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)


# ---------------------------------------------------------------------------
# inspection
# ---------------------------------------------------------------------------


def _table_ddl(connection: sqlite3.Connection, table: str) -> str:
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()
    if row is None:
        raise SystemExit(f"BLOCKED: {table} is missing from the rehearsal database")
    return str(row[0])


def _check_constraints(ddl: str) -> list[str]:
    """Every ``CHECK (...)`` predicate text, in declaration order.

    The rehearsal needs the predicate texts themselves: a rebuild that silently
    drops or edits one changes what the table accepts, and a name-only summary
    would still say "has a check".
    """
    found: list[str] = []
    upper = ddl.upper()
    cursor = 0
    while True:
        start = upper.find("CHECK", cursor)
        if start == -1:
            return found
        open_at = ddl.find("(", start)
        if open_at == -1:
            return found
        depth = 0
        for index in range(open_at, len(ddl)):
            if ddl[index] == "(":
                depth += 1
            elif ddl[index] == ")":
                depth -= 1
                if depth == 0:
                    found.append(" ".join(ddl[open_at + 1:index].split()))
                    cursor = index + 1
                    break
        else:
            return found


def _columns(connection: sqlite3.Connection, table: str) -> list[dict[str, object]]:
    return [
        {
            "name": str(row["name"]),
            "type": str(row["type"]),
            "notNull": bool(row["notnull"]),
            "primaryKey": int(row["pk"]),
        }
        for row in connection.execute(f"PRAGMA table_info({table})")
    ]


def _unique_constraints(connection: sqlite3.Connection, table: str) -> list[list[str]]:
    result: list[list[str]] = []
    for index in connection.execute(f"PRAGMA index_list({table})"):
        if not index["unique"]:
            continue
        if str(index["origin"]) not in {"u", "pk"}:
            continue  # Unique indexes are listed separately under indexes.
        columns = [
            str(row["name"])
            for row in connection.execute(f"PRAGMA index_info({index['name']})")
        ]
        result.append(columns)
    return result


def _foreign_keys(connection: sqlite3.Connection, table: str) -> list[dict[str, object]]:
    grouped: dict[int, dict[str, object]] = {}
    for row in connection.execute(f"PRAGMA foreign_key_list({table})"):
        entry = grouped.setdefault(
            int(row["id"]),
            {
                "references": str(row["table"]),
                "from": [],
                "to": [],
                "onDelete": str(row["on_delete"]),
                "onUpdate": str(row["on_update"]),
            },
        )
        entry["from"].append(str(row["from"]))
        entry["to"].append(str(row["to"]))
    return [grouped[key] for key in sorted(grouped)]


def _inbound_foreign_keys(connection: sqlite3.Connection, table: str) -> list[dict[str, object]]:
    """Who references this table; a rebuild must keep these relationships."""
    tables = [
        str(row["name"])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    ]
    inbound: list[dict[str, object]] = []
    for candidate in sorted(tables):
        if candidate == table:
            continue
        for foreign_key in _foreign_keys(connection, candidate):
            if foreign_key["references"] == table:
                inbound.append({"table": candidate, **foreign_key})
    return inbound


def _indexes(connection: sqlite3.Connection, table: str) -> list[dict[str, object]]:
    return [
        {
            "name": str(row["name"]),
            "unique": bool(row["unique"]),
            "origin": str(row["origin"]),
            "columns": [
                str(info["name"])
                for info in connection.execute(f"PRAGMA index_info({row['name']})")
            ],
            "sql": connection.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?", (row["name"],)
            ).fetchone()[0],
        }
        for row in connection.execute(f"PRAGMA index_list({table})")
    ]


def _trigger_sql(connection: sqlite3.Connection, table: str) -> list[tuple[str, str]]:
    return [
        (str(row[0]), str(row[1]))
        for row in connection.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name = ?"
            " ORDER BY name",
            (table,),
        )
    ]


def _ddl_body_sha256(ddl: str) -> str:
    """Digest of the column and constraint text, not the CREATE header.

    ``ALTER TABLE ... RENAME`` makes SQLite re-quote the table name in the stored
    header (``CREATE TABLE "fsrs_cards"``), which is not a schema change. The body
    is where a dropped CHECK, a lost NOT NULL or a changed foreign key would show.
    """
    body = ddl.partition("(")[2]
    return hashlib.sha256(" ".join(body.split()).encode("utf-8")).hexdigest()


def _row_dump_sha256(connection: sqlite3.Connection, table: str) -> tuple[str, int]:
    """Stable digest of every row, in insertion order (``rowid``)."""
    columns = [str(row["name"]) for row in connection.execute(f"PRAGMA table_info({table})")]
    digest = hashlib.sha256()
    digest.update(("\x1f".join(columns)).encode("utf-8"))
    rows = 0
    for row in connection.execute(f"SELECT {','.join(columns)} FROM {table} ORDER BY rowid"):
        digest.update(b"\x1e")
        digest.update(json.dumps(list(row), ensure_ascii=False, default=str).encode("utf-8"))
        rows += 1
    return digest.hexdigest(), rows


# ---------------------------------------------------------------------------
# rebuild
# ---------------------------------------------------------------------------


def _rebuild_name(table: str) -> str:
    return f"{table}{REBUILD_SUFFIX}"


def probe_without_deferral(connection: sqlite3.Connection, table: str) -> dict[str, object]:
    """Try the same rebuild with FK checks left immediate, then roll it back.

    This is the negative half of the rehearsal: it shows the deferral is doing
    work, on this table, with these inbound keys. On these SQLite builds an
    immediate ``DROP TABLE`` refuses while child rows still reference the parent,
    so a green rebuild above is evidence about the technique rather than about a
    database with no references.
    """
    ddl = _table_ddl(connection, table)
    inbound = _inbound_foreign_keys(connection, table)
    connection.execute("BEGIN IMMEDIATE")
    try:
        connection.execute(f"CREATE TABLE {_rebuild_name(table)} (" + ddl.partition("(")[2])
        column_list = ",".join(
            str(row["name"]) for row in connection.execute(f"PRAGMA table_info({table})")
        )
        connection.execute(
            f"INSERT INTO {_rebuild_name(table)} ({column_list})"
            f" SELECT {column_list} FROM {table}"
        )
        connection.execute(f"DROP TABLE {table}")
        connection.execute(f"ALTER TABLE {_rebuild_name(table)} RENAME TO {table}")
        outcome = "NO FAILURE"
    except sqlite3.Error as exc:
        outcome = f"{type(exc).__name__}: {exc}"
    finally:
        connection.rollback()
    return {
        "table": table,
        "inboundForeignKeys": inbound,
        "foreignKeysPragma": connection.execute("PRAGMA foreign_keys").fetchone()[0],
        "outcome": outcome,
        "refusedWithoutDeferral": outcome != "NO FAILURE",
    }


def rehearse(connection: sqlite3.Connection, table: str) -> dict[str, object]:
    """Rebuild one table with its own DDL inside the runner's transaction shape."""
    ddl = _table_ddl(connection, table)
    before_ddl_body_sha256 = _ddl_body_sha256(ddl)
    row_hash_before, rows_before = _row_dump_sha256(connection, table)
    constraints = {
        "checks": _check_constraints(ddl),
        "unique": _unique_constraints(connection, table),
        "foreignKeys": _foreign_keys(connection, table),
        "columns": _columns(connection, table),
    }
    indexes = _indexes(connection, table)
    triggers = _trigger_sql(connection, table)
    inbound = _inbound_foreign_keys(connection, table)

    connection.execute("BEGIN IMMEDIATE")
    try:
        connection.execute(
            f"CREATE TABLE {_rebuild_name(table)} (" + ddl.partition("(")[2]
        )
        column_list = ",".join(str(row["name"]) for row in connection.execute(
            f"PRAGMA table_info({table})"
        ))
        started = time.perf_counter()
        connection.execute(
            f"INSERT INTO {_rebuild_name(table)} ({column_list})"
            f" SELECT {column_list} FROM {table}"
        )
        # The only constraint switch available inside the runner's transaction.
        connection.execute("PRAGMA defer_foreign_keys = ON")
        connection.execute(f"DROP TABLE {table}")
        connection.execute(f"ALTER TABLE {_rebuild_name(table)} RENAME TO {table}")
        for index in indexes:
            if index["sql"]:
                connection.execute(str(index["sql"]))
        for _name, sql in triggers:
            connection.execute(sql)
        connection.execute("PRAGMA defer_foreign_keys = OFF")
        elapsed = time.perf_counter() - started
        if not connection.in_transaction:
            raise RuntimeError("the rebuild ended its transaction; the runner would reject it")
        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            tables = ", ".join(sorted({str(row[0]) for row in violations}))
            raise RuntimeError(f"foreign_key_check reported violations in: {tables}")
        connection.commit()
    except BaseException:
        connection.rollback()
        raise

    after_ddl = _table_ddl(connection, table)
    row_hash_after, rows_after = _row_dump_sha256(connection, table)
    after = {
        "checks": _check_constraints(after_ddl),
        "unique": _unique_constraints(connection, table),
        "foreignKeys": _foreign_keys(connection, table),
        "columns": _columns(connection, table),
    }
    report: dict[str, object] = {
        "table": table,
        "rowCountBefore": rows_before,
        "rowCountAfter": rows_after,
        "constraintsBefore": constraints,
        "constraintsAfter": after,
        "indexesBefore": sorted(indexes, key=lambda index: str(index["name"])),
        "indexesAfter": sorted(
            _indexes(connection, table), key=lambda index: str(index["name"])
        ),
        "triggersRestored": [name for name, _sql in _trigger_sql(connection, table)],
        "inboundForeignKeys": inbound,
        "inboundForeignKeysAfter": _inbound_foreign_keys(connection, table),
        "rebuildSeconds": round(elapsed, 6),
        "rowDumpSha256Before": row_hash_before,
        "rowDumpSha256After": row_hash_after,
        "ddlBodySha256Before": before_ddl_body_sha256,
        "ddlBodySha256After": _ddl_body_sha256(after_ddl),
        "headerQuotingChanged": ddl.partition("(")[0].strip()
        != after_ddl.partition("(")[0].strip(),
        "tableDdlBefore": ddl,
        "tableDdlAfter": after_ddl,
        "deferral": "BEGIN IMMEDIATE + PRAGMA defer_foreign_keys=ON, off before the step returns",
        "foreignKeyCheck": [
            {"table": str(row[0]), "rowid": row[1], "parent": str(row[2]), "fkid": row[3]}
            for row in connection.execute("PRAGMA foreign_key_check")
        ],
        "integrityCheck": str(connection.execute("PRAGMA integrity_check").fetchone()[0]),
    }
    failures = [
        label
        for label, ok in (
            ("row_count", rows_before == rows_after),
            ("row_dump", row_hash_before == row_hash_after),
            (
                "ddl_body",
                _ddl_body_sha256(after_ddl) == before_ddl_body_sha256,
            ),
            ("checks", after["checks"] == constraints["checks"]),
            ("unique", after["unique"] == constraints["unique"]),
            ("foreign_keys", after["foreignKeys"] == constraints["foreignKeys"]),
            ("columns", after["columns"] == constraints["columns"]),
            (
                "indexes",
                sorted(
                    ((index["name"], index["columns"]) for index in _indexes(connection, table)),
                    key=lambda item: item[0],
                )
                == sorted(
                    ((index["name"], index["columns"]) for index in indexes),
                    key=lambda item: item[0],
                ),
            ),
            ("inbound_foreign_keys", _inbound_foreign_keys(connection, table) == inbound),
            ("foreign_key_check", report["foreignKeyCheck"] == []),
            ("integrity_check", report["integrityCheck"] == "ok"),
        )
        if not ok
    ]
    report["failures"] = failures
    report["result"] = "PASS" if not failures else "FAIL"
    return report


def rehearse_all(source: Path, out_dir: Path) -> int:
    """One isolated copy per table, one report per table."""
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, object]] = []
    for table in TABLES:
        work_dir = out_dir / "work" / table
        work_dir.mkdir(parents=True, exist_ok=True)
        isolated = work_dir / f"{uuid.uuid4().hex}-{source.name}"
        copy_database(source, isolated)
        try:
            with closing(database.get_connection(isolated)) as connection:
                probe = probe_without_deferral(connection, table)
                report = rehearse(connection, table)
        except BaseException as exc:  # noqa: BLE001 - reported, not hidden
            probe = {"table": table, "outcome": f"{type(exc).__name__}: {exc}"}
            report = {"table": table, "result": "FAIL", "error": f"{type(exc).__name__}: {exc}"}
        finally:
            isolated.unlink(missing_ok=True)
        report["withoutDeferralProbe"] = probe
        report["isolatedCopy"] = str(isolated.relative_to(out_dir))
        results.append(report)
        (out_dir / f"rehearsal-{table}.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(
            f"{table}: {report['result']} rows={report.get('rowCountBefore')} "
            f"seconds={report.get('rebuildSeconds')} "
            f"rows_equal={report.get('rowDumpSha256Before') == report.get('rowDumpSha256After')} "
            f"fk_violations={len(report.get('foreignKeyCheck') or [])} "
            f"integrity={report.get('integrityCheck')} "
            f"refused_without_deferral={report.get('withoutDeferralProbe', {}).get('refusedWithoutDeferral')}"
        )
        if report.get("failures"):
            print(f"{table}: failures={report['failures']}")
    (out_dir / "rehearsal-summary.json").write_text(
        json.dumps(
            [
                {
                    "table": report["table"],
                    "result": report["result"],
                    "rowCount": report.get("rowCountBefore"),
                    "rebuildSeconds": report.get("rebuildSeconds"),
                    "rowDumpSha256Match": report.get("rowDumpSha256Before")
                    == report.get("rowDumpSha256After"),
                    "foreignKeyCheck": report.get("foreignKeyCheck"),
                    "integrityCheck": report.get("integrityCheck"),
                    "refusedWithoutDeferral": (report.get("withoutDeferralProbe") or {}).get(
                        "refusedWithoutDeferral"
                    ),
                    "withoutDeferralOutcome": (report.get("withoutDeferralProbe") or {}).get(
                        "outcome"
                    ),
                    "failures": report.get("failures") or ([report["error"]] if "error" in report else []),
                }
                for report in results
            ],
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    failed = [report["table"] for report in results if report["result"] != "PASS"]
    if failed:
        print(f"FAIL: {', '.join(failed)} — do not start P2")
        return 1
    print("PASS: all three tables rebuilt with identical DDL, rows, constraints and references")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, help="database to copy; never modified in place")
    parser.add_argument("--out", type=Path, required=True, help="directory for the three reports")
    parser.add_argument("--units", type=int, default=4, help="synthetic units (default 4)")
    parser.add_argument(
        "--cards-per-unit", type=int, default=2, help="synthetic cards per unit (default 2)"
    )
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    scratch = args.out / "work" / "source"
    scratch.mkdir(parents=True, exist_ok=True)
    if args.source is not None:
        if not args.source.is_file():
            print(f"BLOCKED: {args.source} is not a file", file=sys.stderr)
            return 2
        source = scratch / f"copy-{uuid.uuid4().hex}-{args.source.name}"
        copy_database(args.source, source)
        print(f"source: {args.source} (copied, never modified)")
    else:
        source = scratch / f"synthetic-{uuid.uuid4().hex}.sqlite3"
        build_synthetic_database(
            source, unit_count=args.units, cards_per_unit=args.cards_per_unit
        )
        print(f"source: synthetic database at {source} ({args.units} units)")
    try:
        return rehearse_all(source, args.out)
    finally:
        source.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
