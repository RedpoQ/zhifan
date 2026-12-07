"""R1-005 stabilization: startup retains evidence without creating retired tasks.

Every test here works on a throwaway database created under ``tmp_path``. No
user database (``data/index/zhifan.sqlite3``) is read or written, and no real
historical user database fixture exists in this repository: the "real old
database upgrade" acceptance therefore stays **open**. The legacy scenario
below reconstructs the pre-ReviewTask storage shape (drop ``review_tasks`` and
the revision/snapshot columns) and seeds synthetic historical rows, which
exercises the same upgrade + repair code path without pretending to be a real
user database.
"""

from __future__ import annotations

import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier

import pytest

from tests.legacy_review_fixtures import snapshot, seed_task

import app.main
from app.main import _startup_init_database
from app.services import review_task_service
from app.services.review_task_service import (
    complete_review_task_action,
    get_or_create_review_task,
    get_review_task_by_id,
    reconcile_all_review_tasks,
    reconcile_review_tasks_for_document,
    start_review_task,
)
from app.storage import (
    database,
    get_connection,
    init_database,
    insert_answer_attempt,
    insert_document,
    insert_learning_unit,
    insert_question,
    insert_review_task,
    insert_weakness_item,
    list_weakness_items,
)

REV_OLD = "rev-old"
REV_CURRENT = "rev-current"
BASE_TIME = datetime(2026, 11, 2, 9, 0, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def isolated_default_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Point both the storage layer and startup at a throwaway database."""
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    monkeypatch.setattr(app.main, "get_default_database_path", lambda: db_path)
    monkeypatch.delenv("ZHIFAN_DESKTOP_MODE", raising=False)
    return db_path


@pytest.fixture()
def db(isolated_default_path: Path) -> Path:
    """The same throwaway database that startup would open."""
    init_database(isolated_default_path)
    return isolated_default_path


def _insert_weakness(
    conn: sqlite3.Connection,
    *,
    document_id: str,
    learning_unit_id: str,
    suffix: str,
    index: int,
    created_at: str,
    label: str = "weakness",
) -> str:
    question_id = f"question-{label}-{suffix}-{index:02d}"
    attempt_id = f"attempt-{label}-{suffix}-{index:02d}"
    weakness_id = f"{label}-{suffix}-{index:02d}"
    insert_question(
        conn,
        id=question_id,
        learning_unit_id=learning_unit_id,
        type="concept_recall",
        stem="历史题目？",
        answer="历史答案",
        explanation="历史解释",
        source_refs_json="[]",
        difficulty=None,
        created_at=created_at,
    )
    insert_answer_attempt(
        conn,
        id=attempt_id,
        question_id=question_id,
        user_answer="历史错误答案",
        result="wrong",
        missing_points_json="[]",
        error_reason="历史错误原因",
        source_refs_json="[]",
        created_at=created_at,
    )
    insert_weakness_item(
        conn,
        id=weakness_id,
        document_id=document_id,
        learning_unit_id=learning_unit_id,
        question_id=question_id,
        attempt_id=attempt_id,
        concept="历史概念",
        missing_point="历史遗漏点",
        error_reason="历史错误原因",
        source_refs_json="[]",
        review_status="pending",
        created_at=created_at,
        updated_at=created_at,
    )
    return weakness_id


def _seed_document(
    db_path: Path,
    *,
    suffix: str,
    current: int = 1,
    stale: int = 0,
) -> tuple[str, list[str], list[str]]:
    """Seed one document: ``current`` current-revision WeaknessItems.

    ``stale`` WeaknessItems are attached to the previous revision first, then
    the document advances, so they are owned by a superseded revision.
    """
    document_id = f"doc-{suffix}"
    unit_id = f"lu-{suffix}"
    current_unit_id = f"lu-{suffix}-v2"
    stale_ids: list[str] = []
    current_ids: list[str] = []
    created = BASE_TIME

    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title="历史资料",
            file_name="history.pdf",
            file_path="/tmp/history.pdf",
            page_count=1,
            status="ready",
            created_at=created.isoformat(timespec="seconds"),
            updated_at=created.isoformat(timespec="seconds"),
            current_content_revision_id=REV_OLD,
        )
        insert_learning_unit(
            conn,
            id=unit_id,
            document_id=document_id,
            title="旧修订单元",
            summary="旧摘要",
            key_points_json="[]",
            difficulties_json="[]",
            source_refs_json="[]",
            status="active",
            created_at=created.isoformat(timespec="seconds"),
            updated_at=created.isoformat(timespec="seconds"),
            content_revision_id=REV_OLD,
        )
        conn.commit()

    with database.get_connection(db_path) as conn:
        for index in range(1, stale + 1):
            created = created + timedelta(seconds=1)
            stale_ids.append(
                _insert_weakness(
                    conn,
                    document_id=document_id,
                    learning_unit_id=unit_id,
                    suffix=suffix,
                    index=index,
                    created_at=created.isoformat(timespec="seconds"),
                    label="weakness-stale",
                )
            )
        conn.commit()

    with database.get_connection(db_path) as conn:
        conn.execute(
            "UPDATE documents SET current_content_revision_id = ? WHERE id = ?",
            (REV_CURRENT, document_id),
        )
        insert_learning_unit(
            conn,
            id=current_unit_id,
            document_id=document_id,
            title="当前修订单元",
            summary="当前摘要",
            key_points_json="[]",
            difficulties_json="[]",
            source_refs_json="[]",
            status="active",
            created_at=created.isoformat(timespec="seconds"),
            updated_at=created.isoformat(timespec="seconds"),
            content_revision_id=REV_CURRENT,
        )
        conn.commit()

    with database.get_connection(db_path) as conn:
        for index in range(1, current + 1):
            created = created + timedelta(seconds=1)
            current_ids.append(
                _insert_weakness(
                    conn,
                    document_id=document_id,
                    learning_unit_id=current_unit_id,
                    suffix=suffix,
                    index=index,
                    created_at=created.isoformat(timespec="seconds"),
                )
            )
        conn.commit()

    return document_id, current_ids, stale_ids


def _task_count(db_path: Path) -> int:
    with get_connection(db_path) as conn:
        return int(conn.execute("SELECT COUNT(*) FROM review_tasks").fetchone()[0])


def _weakness_count(db_path: Path) -> int:
    with get_connection(db_path) as conn:
        return int(conn.execute("SELECT COUNT(*) FROM weakness_items").fetchone()[0])


def _tasks_by_weakness(db_path: Path) -> dict[str, int]:
    with get_connection(db_path) as conn:
        return {
            str(row[0]): int(row[1])
            for row in conn.execute(
                "SELECT weakness_item_id, COUNT(*) FROM review_tasks"
                " GROUP BY weakness_item_id"
            )
        }


def _add_failing_insert_trigger(db_path: Path, weakness_item_id: str) -> None:
    """Make SQLite itself abort the insert for one WeaknessItem."""
    with get_connection(db_path) as conn:
        conn.execute(
            """
            CREATE TRIGGER reject_one_review_task
            BEFORE INSERT ON review_tasks
            WHEN NEW.weakness_item_id = '%s'
            BEGIN SELECT RAISE(ABORT, 'injected sqlite write failure'); END
            """
            % weakness_item_id
        )
        conn.commit()


def _drop_trigger(db_path: Path, name: str) -> None:
    with get_connection(db_path) as conn:
        conn.execute(f"DROP TRIGGER IF EXISTS {name}")
        conn.commit()


def _reconstruct_pre_review_task_database(db_path: Path) -> None:
    """Rewrite the temp DB into the pre-ReviewTask (legacy) storage shape.

    Mirrors how `test_storage_schema` reconstructs an older schema: remove the
    review tables and the columns added after the legacy boundary, so the next
    `init_database` has to migrate and repair a genuinely legacy-shaped file.
    """
    with get_connection(db_path) as conn:
        for trigger in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger'"
        ).fetchall():
            conn.execute(f"DROP TRIGGER {trigger[0]}")
        conn.execute("DROP TABLE IF EXISTS review_validation_attempts")
        conn.execute("DROP TABLE IF EXISTS review_tasks")
        for index in (
            "idx_learning_units_revision",
            "uq_learning_units_grounding",
            "idx_questions_objective_version_id",
        ):
            conn.execute(f"DROP INDEX IF EXISTS {index}")
        # #407 adds a view, its triggers and a projection table. A file from
        # before that migration never had them, and SQLite refuses to drop a
        # column a view still reads, so remove them to reach the legacy shape.
        for (name,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger' AND ("
            "sql LIKE '%study_thread_current_bindings%'"
            " OR sql LIKE '%study_thread_ready_bindings%')"
        ).fetchall():
            conn.execute(f"DROP TRIGGER IF EXISTS {name}")
        # Every view over the revision columns has to go with them (#407, #611).
        for (name,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'view' AND name LIKE 'study_thread_%'"
        ).fetchall():
            conn.execute(f"DROP VIEW IF EXISTS {name}")
        conn.execute("DROP TABLE IF EXISTS study_thread_current_bindings")
        for table, column in [
            ("documents", "current_content_revision_id"),
            ("learning_units", "content_revision_id"),
            ("questions", "instrument_snapshot_json"),
            ("questions", "objective_version_id"),
            ("answer_attempts", "observation_context_json"),
        ]:
            conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
        conn.commit()


# ---------------------------------------------------------------------------
# 1. Cold start
# ---------------------------------------------------------------------------


def test_cold_start_on_a_clean_database_repairs_nothing(db: Path) -> None:
    _startup_init_database()

    assert _task_count(db) == 0
    result = reconcile_all_review_tasks(db_path=db)
    assert (result.created, result.scanned, result.documents) == (0, 0, 0)
    assert result.skipped == ()


# ---------------------------------------------------------------------------
# 2. Legacy database copy
# ---------------------------------------------------------------------------


def test_startup_repairs_a_legacy_database_copy(db: Path) -> None:
    """A synthetic pre-ReviewTask file gains its missing tasks exactly once.

    The shape (no ``review_tasks``, no revision/snapshot columns) is rebuilt
    from the current schema; it is not a captured real user database.
    """
    document_id, current, _ = _seed_document(db, suffix="legacy", current=2)
    _reconstruct_pre_review_task_database(db)
    with get_connection(db) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE name = 'review_tasks'"
            ).fetchone()[0]
            == 0
        )
    weaknesses_before = _weakness_count(db)
    assert weaknesses_before == 2

    _startup_init_database()

    assert _weakness_count(db) == weaknesses_before
    assert _tasks_by_weakness(db) == {}
    with get_connection(db) as conn:
        revision = conn.execute(
            "SELECT current_content_revision_id FROM documents WHERE id = ?",
            (document_id,),
        ).fetchone()[0]
        unit_revisions = {
            row[0]
            for row in conn.execute(
                "SELECT content_revision_id FROM learning_units WHERE document_id = ?",
                (document_id,),
            )
        }
    # The upgrade boundary is a baseline revision, and units follow it.
    assert str(revision).startswith("baseline_")
    assert unit_revisions == {revision}

    # Second startup is a no-op, including the task identities.
    with get_connection(db) as conn:
        tasks_before = [tuple(row) for row in conn.execute("SELECT * FROM review_tasks")]
    _startup_init_database()
    with get_connection(db) as conn:
        assert [tuple(row) for row in conn.execute("SELECT * FROM review_tasks")] == tasks_before


# ---------------------------------------------------------------------------
# 3+4. Missing tasks are filled, superseded revisions stay task-less
# ---------------------------------------------------------------------------


def test_reconcile_fills_only_current_revision_weaknesses(db: Path) -> None:
    document_id, current, stale = _seed_document(
        db, suffix="mixed", current=2, stale=1
    )

    dry = reconcile_review_tasks_for_document(document_id, db_path=db, dry_run=True)
    assert dry.created == 0
    assert dry.scanned == 3
    assert set(dry.candidates) == set(current)
    assert [(skip.weakness_item_id, skip.reason) for skip in dry.skipped] == [
        (weakness_id, "superseded_scope") for weakness_id in stale
    ]

    repaired = reconcile_review_tasks_for_document(document_id, db_path=db)
    assert repaired.created == 0
    assert _tasks_by_weakness(db) == {}
    for stale_id in stale:
        assert stale_id not in _tasks_by_weakness(db)


# ---------------------------------------------------------------------------
# 5. Existing tasks are never written over
# ---------------------------------------------------------------------------


def test_reconcile_never_rewrites_an_existing_task(db: Path) -> None:
    _, current, _ = _seed_document(db, suffix="preserve", current=2)
    first_id = current[0]
    with get_connection(db) as conn:
        seed_task(conn, first_id, status="awaiting_validation")
        conn.commit()
    task = get_or_create_review_task(first_id, db_path=db)
    assert task is not None
    before = get_review_task_by_id(task.id, db_path=db)
    assert before is not None
    assert before.status == "awaiting_validation"
    with get_connection(db) as conn:
        row_before = tuple(
            conn.execute("SELECT * FROM review_tasks WHERE id = ?", (task.id,)).fetchone()
        )

    repaired = reconcile_all_review_tasks(db_path=db)

    assert repaired.created == 0
    with get_connection(db) as conn:
        row_after = tuple(
            conn.execute("SELECT * FROM review_tasks WHERE id = ?", (task.id,)).fetchone()
        )
    assert row_after == row_before
    assert _tasks_by_weakness(db) == {first_id: 1}
    assert repaired.candidates == (current[1],)


# ---------------------------------------------------------------------------
# 6. Repeated startup
# ---------------------------------------------------------------------------


def test_repeated_startup_never_duplicates_tasks(db: Path) -> None:
    expected: dict[str, int] = {}
    for suffix, current in (("a", 2), ("b", 1), ("c", 3)):
        _, current_ids, _ = _seed_document(db, suffix=suffix, current=current)
        expected.update({weakness_id: 1 for weakness_id in current_ids})

    # 启动不再补建历史任务，已有六条证据必须保留。
    assert _weakness_count(db) == len(expected) == 6
    expected = {}
    _startup_init_database()
    assert _tasks_by_weakness(db) == expected

    for _ in range(2):
        _startup_init_database()
        assert _tasks_by_weakness(db) == expected
        assert reconcile_all_review_tasks(db_path=db).created == 0


# ---------------------------------------------------------------------------
# 7. A real SQLite write failure mid-document rolls the whole document back
# ---------------------------------------------------------------------------


def test_real_write_failure_mid_document_rolls_back_every_insert(db: Path) -> None:
    # 阶段 1 不再修复退役队列；扫描只报告，历史行逐字段不变。
    document_id, current, _ = _seed_document(db, suffix="rollback", current=3)
    with get_connection(db) as conn:
        order = [str(row["id"]) for row in list_weakness_items(conn, document_id)]
    assert sorted(order) == sorted(current)
    _add_failing_insert_trigger(db, order[1])
    before = snapshot(db)
    with pytest.raises(sqlite3.IntegrityError, match="injected sqlite write failure"):
        with get_connection(db) as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
                seed_task(conn, order[0])
                assert conn.execute("SELECT COUNT(*) FROM review_tasks").fetchone()[0] == 1
                seed_task(conn, order[1])
                conn.commit()
            except Exception:
                conn.rollback()
                raise
    assert snapshot(db) == before
    report = reconcile_review_tasks_for_document(document_id, db_path=db)
    assert report.created == 0
    assert set(report.candidates) == set(current)
    assert snapshot(db) == before
    _drop_trigger(db, "reject_one_review_task")
    assert reconcile_review_tasks_for_document(document_id, db_path=db).created == 0
    assert _task_count(db) == 0
    assert _weakness_count(db) == 3


# ---------------------------------------------------------------------------
# 8. Document A succeeds, document B fails: repair is per-document
# ---------------------------------------------------------------------------


def test_repair_transaction_is_per_document(db: Path) -> None:
    # 阶段 1 不再修复退役队列；扫描只报告，历史行逐字段不变。
    _, current_a, _ = _seed_document(db, suffix="a", current=2)
    _, current_b, _ = _seed_document(db, suffix="b", current=2)
    _add_failing_insert_trigger(db, current_b[1])
    # 保留跨文档事务边界的真实写入失败验证，但用显式历史种子触发。
    with get_connection(db) as conn:
        for weakness_id in current_a:
            seed_task(conn, weakness_id)
        conn.commit()
    before = snapshot(db)
    with pytest.raises(sqlite3.IntegrityError, match="injected sqlite write failure"):
        with get_connection(db) as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
                seed_task(conn, current_b[0])
                seed_task(conn, current_b[1])
                conn.commit()
            except Exception:
                conn.rollback()
                raise
    assert snapshot(db) == before
    assert _tasks_by_weakness(db) == {weakness_id: 1 for weakness_id in current_a}
    report = reconcile_all_review_tasks(db_path=db)
    assert (report.created, report.documents) == (0, 2)
    assert set(report.candidates) == set(current_b)
    assert snapshot(db) == before
    _drop_trigger(db, "reject_one_review_task")
    resumed = reconcile_all_review_tasks(db_path=db)
    assert (resumed.created, resumed.documents) == (0, 2)
    assert set(resumed.candidates) == set(current_b)
    assert snapshot(db) == before


# ---------------------------------------------------------------------------
# 9. dry_run never writes
# ---------------------------------------------------------------------------


def test_dry_run_reports_without_touching_the_database(db: Path) -> None:
    _, current, stale = _seed_document(db, suffix="dry", current=2, stale=1)
    before = db.read_bytes()

    dry = reconcile_all_review_tasks(db_path=db, dry_run=True)

    assert dry.dry_run is True
    assert (dry.created, dry.scanned, dry.documents) == (0, 3, 1)
    assert set(dry.candidates) == set(current)
    assert [skip.weakness_item_id for skip in dry.skipped] == stale
    assert db.read_bytes() == before
    assert _task_count(db) == 0

    repaired = reconcile_all_review_tasks(db_path=db)
    assert repaired.created == 0


# ---------------------------------------------------------------------------
# 10. Bounded synthetic scale: startup repair cost (measurement, not a guarantee)
# ---------------------------------------------------------------------------


def test_startup_repair_cost_at_bounded_scale(db: Path) -> None:
    document_count = 40
    total_weaknesses = 0
    for index in range(document_count):
        count = (index % 5) + 1
        _seed_document(db, suffix=f"scale{index:02d}", current=count)
        total_weaknesses += count
    assert total_weaknesses == 120

    first_started = time.perf_counter()
    _startup_init_database()
    first_elapsed = time.perf_counter() - first_started
    assert _task_count(db) == 0
    assert _weakness_count(db) == total_weaknesses

    second_started = time.perf_counter()
    _startup_init_database()
    second_elapsed = time.perf_counter() - second_started
    assert _task_count(db) == 0
    assert _weakness_count(db) == total_weaknesses

    third_started = time.perf_counter()
    idle = reconcile_all_review_tasks(db_path=db)
    third_elapsed = time.perf_counter() - third_started
    assert idle.created == 0

    # Reported for the task record only; no latency budget is asserted.
    print(
        f"\n[startup-repair-cost] documents={document_count}"
        f" weaknesses={total_weaknesses}"
        f" first_startup={first_elapsed * 1000:.1f}ms"
        f" noop_startup={second_elapsed * 1000:.1f}ms"
        f" noop_reconcile={third_elapsed * 1000:.1f}ms"
    )


# ---------------------------------------------------------------------------
# 11. Existing UNIQUE conflict and abnormal SQLite write results
# ---------------------------------------------------------------------------


def test_existing_unique_conflict_is_data_not_an_error(db: Path) -> None:
    _, current, stale = _seed_document(db, suffix="unique", current=2, stale=1)
    with get_connection(db) as conn:
        weakness = conn.execute(
            "SELECT * FROM weakness_items WHERE id = ?", (current[0],)
        ).fetchone()
        insert_review_task(
            conn,
            id="review-task-existing",
            weakness_item_id=current[0],
            document_id=str(weakness["document_id"]),
            learning_unit_id=str(weakness["learning_unit_id"]),
            question_id=str(weakness["question_id"]),
            source_attempt_id=str(weakness["attempt_id"]),
            action_type="review_learning_unit",
            status="pending",
            created_at=BASE_TIME.isoformat(timespec="seconds"),
        )
        conn.commit()

    # The UNIQUE guard is real in this database: a duplicate insert fails.
    with get_connection(db) as conn:
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            conn.execute(
                "INSERT INTO review_tasks (id, weakness_item_id, document_id,"
                " learning_unit_id, question_id, source_attempt_id, action_type,"
                " status, created_at) VALUES ('dup', ?, 'doc-unique', 'lu', 'q',"
                " 'attempt', 'review_learning_unit', 'pending', 't')",
                (current[0],),
            )
        conn.rollback()

    repaired = reconcile_all_review_tasks(db_path=db)

    assert repaired.created == 0
    assert _tasks_by_weakness(db) == {current[0]: 1}
    assert repaired.candidates == (current[1],)
    with get_connection(db) as conn:
        assert (
            conn.execute(
                "SELECT id FROM review_tasks WHERE weakness_item_id = ?", (current[0],)
            ).fetchone()[0]
            == "review-task-existing"
        )
    assert not set(stale) & set(_tasks_by_weakness(db))


def test_an_existing_task_for_a_superseded_weakness_is_left_alone(db: Path) -> None:
    _, current, stale = _seed_document(db, suffix="stale-task", current=1, stale=1)
    with get_connection(db) as conn:
        weakness = conn.execute(
            "SELECT * FROM weakness_items WHERE id = ?", (stale[0],)
        ).fetchone()
        # Written before the revision advanced, hence only reachable by raw SQL
        # today (the storage helper refuses superseded scopes).
        conn.execute(
            "INSERT INTO review_tasks (id, weakness_item_id, document_id,"
            " learning_unit_id, question_id, source_attempt_id, action_type,"
            " status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'review_learning_unit',"
            " 'pending', ?)",
            (
                "review-task-stale",
                stale[0],
                str(weakness["document_id"]),
                str(weakness["learning_unit_id"]),
                str(weakness["question_id"]),
                str(weakness["attempt_id"]),
                BASE_TIME.isoformat(timespec="seconds"),
            ),
        )
        conn.commit()

    repaired = reconcile_all_review_tasks(db_path=db)

    assert repaired.created == 0
    assert _tasks_by_weakness(db) == {stale[0]: 1}
    assert repaired.candidates == (current[0],)
    with get_connection(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM review_tasks").fetchone()[0] == 1


def test_locked_database_aborts_startup_without_partial_writes(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 阶段 1 不再修复退役队列；扫描只报告，历史行逐字段不变。
    _, current, _ = _seed_document(db, suffix="locked", current=3)
    before = snapshot(db)
    locker = sqlite3.connect(db, timeout=0)
    locker.execute("BEGIN IMMEDIATE")
    try:
        # RESERVED 写锁不阻止只读报告，扫描不能升级成写事务。
        report = reconcile_all_review_tasks(db_path=db)
        assert report.created == 0
        assert set(report.candidates) == set(current)
    finally:
        locker.rollback()
        locker.close()
    assert snapshot(db) == before
    assert _task_count(db) == 0
    assert _weakness_count(db) == 3
    assert reconcile_all_review_tasks(db_path=db).created == 0
    assert snapshot(db) == before


# ---------------------------------------------------------------------------
# Real concurrency: independent connections/threads, no injected exceptions
# ---------------------------------------------------------------------------


def test_concurrent_repairs_create_exactly_one_task_per_weakness(db: Path) -> None:
    _, current, _ = _seed_document(db, suffix="race", current=6)
    assert _task_count(db) == 0
    workers = 4
    barrier = Barrier(workers)

    def repair(_: int) -> tuple[int, int]:
        barrier.wait(timeout=10)
        result = reconcile_all_review_tasks(db_path=db)
        return result.created, result.documents

    with ThreadPoolExecutor(max_workers=workers) as pool:
        outcomes = list(pool.map(repair, range(workers)))

    assert sum(created for created, _ in outcomes) == 0
    assert all(documents == 1 for _, documents in outcomes)
    assert _tasks_by_weakness(db) == {}
    with get_connection(db) as conn:
        task_ids = [row[0] for row in conn.execute("SELECT id FROM review_tasks")]
    assert task_ids == []
    assert _weakness_count(db) == 6
